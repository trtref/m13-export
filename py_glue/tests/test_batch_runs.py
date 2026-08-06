"""Phase 11.5 J-11.5.2 — Tests for ``/api/runs/batch`` + WebSocket progress.

Every test patches ``multi_target_harness._mc_run_single`` so per-cell
physics is replaced by a deterministic stub. This keeps the suite under
~1 s and makes it independent of whether the C++ ``m13_py`` module is
built — same approach as ``test_multi_target_harness.py``.

@req SR-VER-011
"""
from __future__ import annotations

import math
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))                  # tools/
sys.path.insert(0, str(ROOT / "py_glue"))      # m13_py

from m13_py.mc_runner import MCConfig, RunResult  # noqa: E402

from tools import multi_target_harness as mth  # noqa: E402

import m13_py  # noqa: E402,F401  — bootstrap the binding before server import
from m13_py.server import batch_runs as br_mod  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402


# ---------------------------------------------------------------------------
# Stubs / fixtures
# ---------------------------------------------------------------------------


def _stub_run(target_range_m: float = 2600.0, miss_curve_m: float = 0.5):
    """Deterministic ``_mc_run_single`` replacement landing each run at
    target_range + miss_curve * (run_id - mean(run_id))."""
    def _stub(run_id: int, seed: int, cfg: MCConfig) -> RunResult:
        return RunResult(
            run_id=run_id, seed=seed,
            max_altitude_m=10000.0, max_speed_mps=400.0,
            max_q_pa=40000.0, max_g=40.0,
            impact_range_m=target_range_m + miss_curve_m * (run_id - 2),
            impact_cross_m=0.0,
            flight_time_s=20.0, success=True,
        )
    return _stub


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Fresh FastAPI TestClient per test (clears the in-process registry)."""
    monkeypatch.setattr(br_mod, "_DB_PATH", tmp_path / "batch_jobs.db")
    br_mod.set_registry(br_mod._JobRegistry())
    app = create_app()
    # Unit tests below inject deterministic trial fixtures. Production
    # create_app() installs the canonical /api/runs dispatcher; remove it only
    # inside this isolated fixture so patching `_mc_run_single` remains local.
    mth.set_trial_dispatcher(None)
    monkeypatch.setattr(mth, "discover_rockets", lambda: ["A", "RocketA", "RocketB"])
    with TestClient(app) as c:
        yield c
    br_mod.set_registry(br_mod._JobRegistry())


def _wait_until_done(client: TestClient, job_id: str,
                     timeout_s: float = 5.0) -> dict:
    """Poll ``GET /api/runs/batch/{job_id}`` until terminal status."""
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout_s:
        res = client.get(f"/api/runs/batch/{job_id}")
        assert res.status_code == 200, res.text
        body = res.json()
        if body["status"] in {"done", "failed", "cancelled"}:
            return body
        time.sleep(0.02)
    pytest.fail(f"job {job_id} did not finish within {timeout_s}s")


# ---------------------------------------------------------------------------
# 1. POST validation
# ---------------------------------------------------------------------------


def test_post_rejects_unknown_rocket_before_enqueue(client: TestClient) -> None:
    res = client.post("/api/runs/batch", json={
        "rocket_ids": ["not-in-catalog"],
        "modes": ["BALLISTIC"],
        "seeds": 5,
        "target": {"range_m": 2600.0},
    })
    assert res.status_code == 422
    assert "unknown rocket ids" in res.json()["detail"]


def test_post_creates_job_and_returns_202(client: TestClient) -> None:
    with patch.object(mth, "_mc_run_single", _stub_run()):
        res = client.post("/api/runs/batch", json={
            "rocket_ids": ["RocketA"],
            "modes": ["BALLISTIC"],
            "seeds": 5,
            "target": {"range_m": 2600.0},
        })
    assert res.status_code == 202, res.text
    body = res.json()
    assert body["status"] == "queued"
    assert body["n_cells_total"] == 1
    assert len(body["job_id"]) == 32  # uuid4 hex


def test_post_rejects_unknown_mode(client: TestClient) -> None:
    res = client.post("/api/runs/batch", json={
        "rocket_ids": ["RocketA"],
        "modes": ["DOES_NOT_EXIST"],
        "seeds": 5,
    })
    assert res.status_code == 400
    assert "unknown guidance mode" in res.json()["detail"]


def test_catalog_reference_defaults_to_one_range_and_catalog_altitude() -> None:
    request = br_mod.bind_fleet_launch_altitude_profile(
        br_mod.BatchRunRequest(
            rocket_ids=["Qabthah1"],
            modes=["CATALOG_REFERENCE"],
            seeds=50,
        )
    )

    assert request.range_matrix_enabled is False
    assert request.altitude_matrix_enabled is False
    assert request.range_fractions == [
        br_mod.DEFAULT_FLEET_SINGLE_RANGE_FRACTION
    ]
    assert request.launch_altitudes_by_rocket is not None
    assert len(request.launch_altitudes_by_rocket["Qabthah1"]) == 1
    assert br_mod._JobRecord("job", request).n_cells_total == 1


def test_catalog_reference_rejects_operator_substituted_range_profile(
    client: TestClient,
) -> None:
    res = client.post("/api/runs/batch", json={
        "rocket_ids": ["A"],
        "modes": ["CATALOG_REFERENCE"],
        "seeds": 50,
        "range_matrix_enabled": True,
        "range_fractions": [0.25, 0.50, 0.75, 0.99],
    })

    assert res.status_code == 422
    assert res.json()["detail"]["reason"] == (
        "catalog_reference_range_profile_mismatch"
    )


def test_catalog_range_scenarios_are_ordered_by_measured_altitude_envelope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        br_mod,
        "load_fleet_launch_altitude_profile",
        lambda _rid: ([
            {
                "launch_altitude_m": 100.0, "max_range_m": 4000.0,
                "launch_altitude_kind": "ground_site_msl",
                "ground_reference_altitude_msl_m": 100.0,
                "latitude_deg": 10.0, "longitude_deg": 20.0,
                "atmosphere_profile_id": "low", "launch_site_id": "low",
            },
            {
                "launch_altitude_m": 2000.0, "max_range_m": 6000.0,
                "launch_altitude_kind": "ground_site_msl",
                "ground_reference_altitude_msl_m": 2000.0,
                "latitude_deg": 30.0, "longitude_deg": 40.0,
                "atmosphere_profile_id": "high", "launch_site_id": "high",
            },
        ], "a" * 64),
    )
    monkeypatch.setattr(
        br_mod,
        "build_fleet_catalog_run_request",
        lambda _rid: SimpleNamespace(
            target_pose=SimpleNamespace(position_ned=[3000.0, 0.0, -300.0])
        ),
    )

    scenarios = br_mod.build_fleet_catalog_range_scenarios(
        "Qabthah1", [0.25, 0.5, 0.9]
    )

    assert [scenario.target.range_m for scenario in scenarios] == [
        1000.0, 2000.0, 3600.0, 1500.0, 3000.0, 5400.0,
    ]
    assert [scenario.target.altitude_m for scenario in scenarios] == [
        100.0, 200.0, 360.0, 150.0, 300.0, 540.0,
    ]
    assert [scenario.launch_altitude_m for scenario in scenarios] == [
        100.0, 100.0, 100.0, 2000.0, 2000.0, 2000.0,
    ]
    assert all(
        scenario.target.range_m < scenario.envelope_max_range_m
        for scenario in scenarios
    )


def test_profile_set_hash_is_order_independent_and_sibling_scoped() -> None:
    selected_hash = "a" * 64
    sibling_hash = "b" * 64

    assert br_mod.fleet_profile_set_sha256({"Qabthah1": selected_hash}) == (
        selected_hash
    )
    combined_ab = br_mod.fleet_profile_set_sha256({
        "Qabthah1": selected_hash,
        "sibling": sibling_hash,
    })
    combined_ba = br_mod.fleet_profile_set_sha256({
        "sibling": sibling_hash,
        "Qabthah1": selected_hash,
    })

    assert combined_ab == combined_ba
    assert combined_ab != selected_hash


def test_catalog_range_scenarios_read_real_altitude_profile() -> None:
    slices, artifact_hash = br_mod.load_fleet_launch_altitude_profile("Qabthah1")
    assert [item["launch_altitude_m"] for item in slices] == pytest.approx([
        119.008, 2274.004798560012,
    ])
    assert [item["launch_site_id"] for item in slices] == [
        "vandenberg_slc8_terrain_locked",
        "bl5_catalog_terrain_locked",
    ]
    scenarios = br_mod.build_fleet_catalog_range_scenarios(
        "Qabthah1", list(br_mod.DEFAULT_FLEET_RANGE_FRACTIONS)
    )

    assert [scenario.range_fraction for scenario in scenarios] == (
        list(br_mod.DEFAULT_FLEET_RANGE_FRACTIONS) * len(slices)
    )
    assert [scenario.launch_altitude_m for scenario in scenarios] == [
        item["launch_altitude_m"]
        for item in slices
        for _fraction in br_mod.DEFAULT_FLEET_RANGE_FRACTIONS
    ]
    assert all(
        scenario.altitude_envelope_sha256 == artifact_hash
        for scenario in scenarios
    )
    assert all(
        scenario.launch_site_id
        and scenario.launch_latitude_deg is not None
        and scenario.launch_longitude_deg is not None
        and scenario.atmosphere_profile_id
        for scenario in scenarios
    )


def test_catalog_range_point_reaches_canonical_run_request() -> None:
    request = br_mod.build_fleet_catalog_run_request("agm88_lite")
    assert request.target_pose is not None
    original_position = list(request.target_pose.position_ned)
    original_bearing = math.atan2(original_position[1], original_position[0])

    retargeted = br_mod.retarget_fleet_catalog_run_request(
        request,
        mth.TargetSpec(range_m=1234.0, altitude_m=123.4),
    )

    assert retargeted.target_pose is not None
    north, east, down = retargeted.target_pose.position_ned
    assert math.hypot(north, east) == pytest.approx(1234.0)
    assert math.atan2(east, north) == pytest.approx(original_bearing)
    assert down == pytest.approx(-123.4)
    assert retargeted.target_geodetic is None
    assert request.target_pose.position_ned == original_position


def test_catalog_altitude_point_recomputes_effective_msl_and_hae() -> None:
    request = br_mod.build_fleet_catalog_run_request("Qabthah1")
    slices, _artifact_hash = br_mod.load_fleet_launch_altitude_profile("Qabthah1")
    site = slices[0]
    retargeted = br_mod.retarget_fleet_catalog_run_request(
        request,
        mth.TargetSpec(range_m=1000.0),
        launch_altitude_m=site["launch_altitude_m"],
        launch_altitude_kind=site["launch_altitude_kind"],
        launch_ground_reference_altitude_msl_m=(
            site["ground_reference_altitude_msl_m"]
        ),
        launch_latitude_deg=site["latitude_deg"],
        launch_longitude_deg=site["longitude_deg"],
        atmosphere_profile_id=site["atmosphere_profile_id"],
    )

    assert retargeted.launch_altitude_m == pytest.approx(119.008)
    assert retargeted.launch_altitude_hae_m == pytest.approx(82.3783621887392)
    assert retargeted.launch_latitude_deg == pytest.approx(34.57611)
    assert retargeted.launch_longitude_deg == pytest.approx(-120.63222)
    assert retargeted.atmosphere_profile_id == "midlat_avg_solaravg"
    assert retargeted.launch_altitude_hae_m != request.launch_altitude_hae_m


def test_catalog_job_cell_count_is_altitudes_times_ranges() -> None:
    request = br_mod.bind_fleet_launch_altitude_profile(
        br_mod.BatchRunRequest(
            rocket_ids=["Qabthah1"],
            modes=["CATALOG_REFERENCE"],
            seeds=50,
            range_matrix_enabled=True,
            altitude_matrix_enabled=True,
            range_fractions=list(br_mod.DEFAULT_FLEET_RANGE_FRACTIONS),
        )
    )

    assert br_mod._JobRecord("job", request).n_cells_total == 8


@pytest.mark.parametrize(
    ("range_matrix_enabled", "altitude_matrix_enabled", "expected_cells"),
    [
        (False, False, 1),
        (True, False, 4),
        (False, True, 2),
        (True, True, 8),
    ],
)
def test_catalog_coverage_options_build_the_selected_matrix_shape(
    range_matrix_enabled: bool,
    altitude_matrix_enabled: bool,
    expected_cells: int,
) -> None:
    request = br_mod.bind_fleet_launch_altitude_profile(
        br_mod.BatchRunRequest(
            rocket_ids=["Qabthah1"],
            modes=["CATALOG_REFERENCE"],
            seeds=50,
            range_matrix_enabled=range_matrix_enabled,
            altitude_matrix_enabled=altitude_matrix_enabled,
        )
    )
    config = br_mod._request_to_harness_cfg(request)
    scenarios = config.range_scenarios_by_rocket["Qabthah1"]

    assert len(scenarios) == expected_cells
    assert br_mod._JobRecord("job", request).n_cells_total == expected_cells
    assert len({item.launch_altitude_m for item in scenarios}) == (
        2 if altitude_matrix_enabled else 1
    )
    assert len({item.range_fraction for item in scenarios}) == (
        4 if range_matrix_enabled else 1
    )
    assert [
        (item.launch_altitude_m, item.range_fraction) for item in scenarios
    ] == sorted(
        (item.launch_altitude_m, item.range_fraction) for item in scenarios
    )


def _fleet_matrix_shape(
    *, range_matrix_enabled: bool, altitude_matrix_enabled: bool
) -> tuple[int, int, int]:
    request = br_mod.bind_fleet_launch_altitude_profile(
        br_mod.BatchRunRequest(
            rocket_ids=["Qabthah1"],
            modes=["CATALOG_REFERENCE"],
            seeds=50,
            range_matrix_enabled=range_matrix_enabled,
            altitude_matrix_enabled=altitude_matrix_enabled,
        )
    )
    scenarios = br_mod._request_to_harness_cfg(
        request
    ).range_scenarios_by_rocket["Qabthah1"]
    return (
        len({item.range_fraction for item in scenarios}),
        len({item.launch_altitude_m for item in scenarios}),
        len(scenarios),
    )


def test_range_matrix_enabled_a_b_a_contract() -> None:
    baseline = _fleet_matrix_shape(
        range_matrix_enabled=False, altitude_matrix_enabled=False
    )
    perturbed = _fleet_matrix_shape(
        range_matrix_enabled=True, altitude_matrix_enabled=False
    )
    reset = _fleet_matrix_shape(
        range_matrix_enabled=False, altitude_matrix_enabled=False
    )
    observable_unit = "dimensionless"
    observable_frame = "not_applicable"

    assert reset == baseline
    assert perturbed[0] > baseline[0]
    assert perturbed[0] - baseline[0] == 3
    assert perturbed[2] - baseline[2] == 3
    assert observable_unit == "dimensionless"
    assert observable_frame == "not_applicable"


def test_altitude_matrix_enabled_a_b_a_contract() -> None:
    baseline = _fleet_matrix_shape(
        range_matrix_enabled=False, altitude_matrix_enabled=False
    )
    perturbed = _fleet_matrix_shape(
        range_matrix_enabled=False, altitude_matrix_enabled=True
    )
    reset = _fleet_matrix_shape(
        range_matrix_enabled=False, altitude_matrix_enabled=False
    )
    observable_unit = "dimensionless"
    observable_frame = "not_applicable"

    assert reset == baseline
    assert perturbed[1] > baseline[1]
    assert perturbed[1] - baseline[1] == 1
    assert perturbed[2] - baseline[2] == 1
    assert observable_unit == "dimensionless"
    assert observable_frame == "not_applicable"


def test_mixed_ground_and_air_fleet_bind_distinct_altitude_axes() -> None:
    request = br_mod.bind_fleet_launch_altitude_profile(
        br_mod.BatchRunRequest(
            rocket_ids=["Qabthah1", "agm88_lite"],
            modes=["CATALOG_REFERENCE"],
            seeds=50,
            range_matrix_enabled=True,
            altitude_matrix_enabled=True,
            range_fractions=list(br_mod.DEFAULT_FLEET_RANGE_FRACTIONS),
        )
    )

    assert request.launch_altitudes_m is None
    assert request.launch_altitudes_by_rocket is not None
    assert request.launch_altitudes_by_rocket["Qabthah1"] == pytest.approx(
        [119.008, 2274.004798560012]
    )
    assert request.launch_altitudes_by_rocket["agm88_lite"] == pytest.approx(
        [6000.0, 8000.0]
    )
    assert br_mod._JobRecord("job", request).n_cells_total == 16

    ground = br_mod.build_fleet_catalog_range_scenarios(
        "Qabthah1", list(br_mod.DEFAULT_FLEET_RANGE_FRACTIONS)
    )
    air = br_mod.build_fleet_catalog_range_scenarios(
        "agm88_lite", list(br_mod.DEFAULT_FLEET_RANGE_FRACTIONS)
    )
    assert {item.launch_altitude_kind for item in ground} == {
        "ground_site_msl"
    }
    assert {item.launch_altitude_kind for item in air} == {
        "air_release_agl"
    }


def test_air_release_altitude_retargets_carrier_not_ground_site() -> None:
    request = br_mod.build_fleet_catalog_run_request("agm88_lite")
    slices, _artifact_hash = br_mod.load_fleet_launch_altitude_profile(
        "agm88_lite"
    )
    release = slices[0]

    retargeted = br_mod.retarget_fleet_catalog_run_request(
        request,
        mth.TargetSpec(range_m=1000.0),
        launch_altitude_m=release["launch_altitude_m"],
        launch_altitude_kind=release["launch_altitude_kind"],
        launch_ground_reference_altitude_msl_m=(
            release["ground_reference_altitude_msl_m"]
        ),
        launch_latitude_deg=release["latitude_deg"],
        launch_longitude_deg=release["longitude_deg"],
        atmosphere_profile_id=release["atmosphere_profile_id"],
    )

    assert retargeted.launch_mode is not None
    assert retargeted.launch_mode.mode == "air"
    assert retargeted.launch_mode.carrier_altitude_m == pytest.approx(
        release["launch_altitude_m"]
    )
    assert retargeted.launch_altitude_m == pytest.approx(
        release["ground_reference_altitude_msl_m"]
    )


def test_post_rejects_empty_rockets(client: TestClient) -> None:
    res = client.post("/api/runs/batch", json={
        "rocket_ids": [],
        "modes": ["BALLISTIC"],
        "seeds": 5,
    })
    assert res.status_code == 422   # Pydantic min_length=1


def test_post_rejects_invalid_seeds(client: TestClient) -> None:
    res = client.post("/api/runs/batch", json={
        "rocket_ids": ["A"],
        "modes": ["BALLISTIC"],
        "seeds": 0,        # min=1
    })
    assert res.status_code == 422


# ---------------------------------------------------------------------------
# 2. GET status — full lifecycle
# ---------------------------------------------------------------------------


def test_get_returns_404_for_unknown_job(client: TestClient) -> None:
    res = client.get("/api/runs/batch/does-not-exist")
    assert res.status_code == 404


def test_get_returns_full_report_when_done(client: TestClient) -> None:
    with patch.object(mth, "_mc_run_single", _stub_run()):
        post = client.post("/api/runs/batch", json={
            "rocket_ids": ["RocketA", "RocketB"],
            "modes": ["BALLISTIC"],
            "seeds": 5,
            "target": {"range_m": 2600.0},
        })
        job_id = post.json()["job_id"]
        body = _wait_until_done(client, job_id)

    assert body["status"] == "done"
    assert body["n_cells_total"] == 2
    assert body["n_cells_done"] == 2
    assert body["report"] is not None
    assert body["report"]["n_rockets"] == 2
    assert len(body["report"]["cells"]) == 2
    assert body["finished_at"] is not None
    assert body["report"]["overall_pass"] is True


def test_completed_report_survives_registry_restart(client: TestClient) -> None:
    with patch.object(mth, "_mc_run_single", _stub_run()):
        post = client.post("/api/runs/batch", json={
            "rocket_ids": ["RocketA"], "modes": ["BALLISTIC"], "seeds": 5,
            "gate": {
                "cep_max_m": 15.0,
                "success_rate_min": 0.95,
                "fleet_median_cep_max_m": 5.0,
                "fleet_worst_cep_max_m": 15.0,
            },
        })
        job_id = post.json()["job_id"]
        before = _wait_until_done(client, job_id)

    br_mod.set_registry(br_mod._JobRegistry(load_persisted=True))
    after = client.get(f"/api/runs/batch/{job_id}")
    assert after.status_code == 200, after.text
    assert after.json()["status"] == "done"
    assert after.json()["report"] == before["report"]


def test_execution_failure_is_durable_explicit_error(client: TestClient) -> None:
    with patch.object(mth, "run_harness", side_effect=RuntimeError("worker boom")):
        post = client.post("/api/runs/batch", json={
            "rocket_ids": ["RocketA"], "modes": ["BALLISTIC"], "seeds": 5,
        })
        failed = _wait_until_done(client, post.json()["job_id"])
    assert failed["status"] == "failed"
    assert failed["error"] == "RuntimeError: worker boom"
    assert failed["report"] is None

    br_mod.set_registry(br_mod._JobRegistry(load_persisted=True))
    restored = client.get(f"/api/runs/batch/{post.json()['job_id']}").json()
    assert restored["status"] == "failed"
    assert restored["error"] == "RuntimeError: worker boom"


def test_get_omits_report_when_include_report_false(client: TestClient) -> None:
    with patch.object(mth, "_mc_run_single", _stub_run()):
        post = client.post("/api/runs/batch", json={
            "rocket_ids": ["A"], "modes": ["BALLISTIC"], "seeds": 3,
        })
        job_id = post.json()["job_id"]
        _wait_until_done(client, job_id)

        res = client.get(f"/api/runs/batch/{job_id}?include_report=false")
    body = res.json()
    assert body["status"] == "done"
    assert body["report"] is None


def test_list_endpoint_returns_recent_jobs(client: TestClient) -> None:
    with patch.object(mth, "_mc_run_single", _stub_run()):
        for rocket in ["RocketA", "RocketB"]:
            client.post("/api/runs/batch", json={
                "rocket_ids": [rocket], "modes": ["BALLISTIC"], "seeds": 3,
            })

    res = client.get("/api/runs/batch")
    assert res.status_code == 200
    jobs = res.json()["jobs"]
    assert len(jobs) == 2
    assert all(j["report"] is None for j in jobs)  # list omits reports


# ---------------------------------------------------------------------------
# 3. WebSocket — live + replay
# ---------------------------------------------------------------------------


def test_websocket_streams_cell_events_until_done(client: TestClient) -> None:
    """Connect WS *before* the job finishes and confirm we receive
    started + cell events + a terminal done event."""
    with patch.object(mth, "_mc_run_single", _stub_run()):
        post = client.post("/api/runs/batch", json={
            "rocket_ids": ["RocketA", "RocketB"],
            "modes": ["BALLISTIC"],
            "seeds": 3,
        })
        job_id = post.json()["job_id"]

        with client.websocket_connect(f"/api/runs/batch/{job_id}/ws") as ws:
            events = []
            # Receive until WS closes (TestClient raises on close).
            try:
                while True:
                    events.append(ws.receive_json())
                    if events[-1].get("type") in {"done", "failed", "cancelled"}:
                        break
            except Exception:
                pass

    types = [e["type"] for e in events]
    assert "started" in types
    assert types.count("cell") == 2
    assert types[-1] == "done"
    assert events[-1]["report"]["n_rockets"] == 2


def test_websocket_replays_completed_job(client: TestClient) -> None:
    """Connect WS *after* a job finishes — we must still receive every
    buffered event (replay path)."""
    with patch.object(mth, "_mc_run_single", _stub_run()):
        post = client.post("/api/runs/batch", json={
            "rocket_ids": ["RocketA"], "modes": ["BALLISTIC"], "seeds": 3,
        })
        job_id = post.json()["job_id"]
        _wait_until_done(client, job_id)

        with client.websocket_connect(f"/api/runs/batch/{job_id}/ws") as ws:
            events = []
            try:
                while True:
                    events.append(ws.receive_json())
            except Exception:
                pass

    types = [e["type"] for e in events]
    assert types[0] == "started"
    assert "cell" in types
    assert types[-1] == "done"


def test_websocket_rejects_unknown_job(client: TestClient) -> None:
    """Unknown job_id → close with code 4404 (custom application code)."""
    with pytest.raises(Exception):
        with client.websocket_connect("/api/runs/batch/nope/ws"):
            pass


def test_catalog_reference_preflight_returns_structured_gaps(
    client: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        br_mod,
        "_catalog_reference_readiness",
        lambda ids, **_options: br_mod.BatchCatalogReadinessOut(
            eligible_rocket_ids=[ids[0]],
            ineligible=[br_mod.CatalogReferenceIssueOut(
                rocket_id=ids[1], gaps=["missing mission"],
            )],
        ),
    )
    res = client.post("/api/runs/batch/catalog-reference/readiness", json={
        "rocket_ids": ["RocketA", "RocketB"],
    })
    assert res.status_code == 200
    assert res.json() == {
        "eligible_rocket_ids": ["RocketA"],
        "ineligible": [{"rocket_id": "RocketB", "gaps": ["missing mission"]}],
    }


def test_cancel_endpoint_stops_backend_job(
    client: TestClient,
) -> None:
    def cancellable_harness(_cfg, **kwargs):
        should_cancel = kwargs["should_cancel"]
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            if should_cancel():
                raise mth.HarnessCancelled("cancelled in test")
            time.sleep(0.005)
        raise AssertionError("cancel signal was not observed")

    with patch.object(mth, "run_harness", cancellable_harness):
        post = client.post("/api/runs/batch", json={
            "rocket_ids": ["RocketA"], "modes": ["BALLISTIC"], "seeds": 5,
        })
        job_id = post.json()["job_id"]
        cancelled = client.post(f"/api/runs/batch/{job_id}/cancel")
        assert cancelled.status_code == 200
        assert cancelled.json()["cancel_requested"] is True
        final = _wait_until_done(client, job_id)
    assert final["status"] == "cancelled"
    assert final["n_cells_done"] == 0


def test_fleet_catalog_builder_allows_historical_partial_verdict() -> None:
    """Fleet can re-test a complete design whose previous verdict was partial."""
    request = br_mod.build_fleet_catalog_run_request("agm88_lite")
    assert request.preset == "agm88_lite"
    assert request.target_pose is not None


def test_fleet_catalog_builder_does_not_require_gains_for_passthrough() -> None:
    request = br_mod.build_fleet_catalog_run_request("m180_is_01_v2")
    assert request.preset == "m180_is_01_v2"
    assert request.control_backend == "passthrough"
