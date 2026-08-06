"""J-CAT-LIVE (ROCKET_CATALOG_LIVE_SCENARIO_PLAN §5.1) — catalog-reference
scenarios are a LIVE projection of the rocket data folder.

Session 1 (backend) acceptance: a catalog-reference persists identity only;
its drafts + completeness are rebuilt from ``rocket_properties.yaml`` on every
read (GET / run), never served from a stored copy. A pre-plan record that
copied drafts is read over. A missing source rocket fails loud. Draft writes
onto a catalog-reference are rejected regardless of the locked flag.

@req SR-DSN-SCENARIO-PERSIST-006 Rule #13 Rule #16
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Iterator

os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)
os.environ.setdefault(
    "JIHAD_USERS",
    "alice:passa:engineer|approver|viewer,"
    "bob:passb:engineer|approver|viewer",
)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import pytest  # noqa: E402
from fastapi import HTTPException  # noqa: E402

from m13_py.server import audit, catalog_scenarios, rockets, scenarios  # noqa: E402


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch) -> Iterator[Path]:
    db_path = tmp_path / "scenarios.db"
    monkeypatch.setattr(scenarios, "_DB_PATH", db_path)
    scenarios._reset_for_tests()
    # J-R7.RULE76 test-isolation — update_scenario audits locked-update
    # rejections; point the audit chain at a tmp DB so the suite never
    # replays (or appends to) the developer's on-disk chain.
    monkeypatch.setattr(audit, "_DB_PATH", tmp_path / "audit_chain.db")
    audit._reset_for_tests()
    yield db_path
    scenarios._reset_for_tests()
    audit._reset_for_tests()


def _create_reference(rocket_id: str = "Qabthah1"):
    return catalog_scenarios.create_from_catalog(
        rocket_id,
        catalog_scenarios.CatalogScenarioCreate(mode="reference", name=None),
    )


def test_reference_persists_identity_only_drafts_are_live() -> None:
    """The stored row carries empty drafts; GET hydrates them from the folder."""
    created = _create_reference("Qabthah1")

    # The persisted row is identity-only (no copied drafts).
    with scenarios._store.lock:
        stored = scenarios._store.data[created.id]
    assert stored.vehicle_draft == {}
    assert stored.mission_draft == {}
    assert stored.gnc_draft == {}
    assert stored.sim_draft is None

    # GET rebuilds the drafts live from the catalog folder.
    got = scenarios.get_scenario(created.id)
    assert got.vehicle_draft.get("cloneSource") == "Qabthah1"
    # J-CAT-NAV-TUNING — the navigation slice carries the backend PLUS the
    # catalog-locked EKF tuning (recommended_gnc.navigation_tuning).
    nav = got.gnc_draft.get("navigation")
    assert nav["backend"] == "ekf15"
    assert nav["ekfQDiag"] == [0.05, 0.005, 0.0001, 0.000001]
    assert nav["ekfRDiag"] == [4.0, 0.04, 1.0]
    assert got.gnc_draft.get("guidance", {}).get("program")
    # The 201 response body is already live too (built, not the thin row).
    assert created.vehicle_draft.get("cloneSource") == "Qabthah1"


def test_agm88_air_launch_catalog_projects_verified_gnc_setup() -> None:
    """AGM-88's verified carrier release and GNC stack stay catalog-owned.

    LaunchSetupSpec is a stricter persisted ground companion ([1, 90]); the
    catalog projection must not copy the negative carrier pitch into it and
    invalidate the wizard.
    """
    got = scenarios.get_scenario(_create_reference("agm88_lite").id)

    assert got.mission_draft["launchMode"]["mode"] == "air"
    assert got.mission_draft["launchMode"] == {
        "mode": "air",
        "launcher_type": "aircraft_pylon",
        "carrier_altitude_m": 8000.0,
        "carrier_speed_mps": 280.0,
        "carrier_heading_deg": -0.06,
        "carrier_pitch_deg": -26.4,
        "carrier_bank_deg": 0.0,
        "release_pitch_offset_deg": 0.0,
        "release_heading_offset_deg": 0.0,
        "release_separation_mps": 0.0,
        "drop_delay_s": 0.0,
    }
    assert got.mission_draft["launchSetup"]["elevation_deg"] == 1.0
    assert got.catalog_completeness is not None
    assert got.catalog_completeness.ok is True
    assert got.catalog_completeness.gaps == []
    assert got.gnc_draft["control"]["backend"] == "sliding-mode-control"
    assert got.gnc_draft["control"]["params"]["smc_k_yaw"] == 30
    assert got.gnc_draft["allocation"]["backend"] == "fins"
    program = got.gnc_draft["guidance"]["program"]
    assert [segment["lawId"] for segment in program] == [
        "ballistic",
        "glide",
        "clos",
    ]
    assert program[1]["guard"] == "range_to_go_below"
    assert program[1]["guardValue"] == 4000
    sensors = got.gnc_draft["sensors"]
    assert sensors["mode"] == "library"
    assert sensors["imu"]["chipRef"] == "bmi088"
    assert sensors["baro"]["chipRef"] == "bmp388"
    assert sensors["perPhase"]["boost"]["baro"] is True
    assert sensors["perPhase"]["terminal"]["baro"] is False
    # Physical passive-RF hardware remains in the vehicle catalog, but this
    # verified CLOS campaign explicitly leaves it disabled.
    assert got.gnc_draft["seeker"] == {"enabled": False, "config": None}


def test_reference_reads_over_stale_stored_drafts() -> None:
    """A pre-plan record that copied drafts is ignored — the folder wins."""
    now = scenarios._now()
    stale = scenarios.Scenario(
        id="stale-reference",
        name="Stale reference",
        notes="",
        kind="catalog-reference",
        source_rocket_id="Qabthah1",
        locked=True,
        catalog_completeness=scenarios.CatalogCompleteness(ok=False, gaps=["x"]),
        created_at=now,
        updated_at=now,
        last_run_id=None,
        vehicle_draft={"cloneSource": "STALE", "frame": {"length_m": 0.1}},
        mission_draft={"missionType": "STALE"},
        gnc_draft={"navigation": {"backend": "STALE"}},
        sim_draft=None,
    )
    scenarios._store_server_scenario(stale)

    got = scenarios.get_scenario("stale-reference")
    # Stored stale values are read over by the live catalog projection.
    assert got.vehicle_draft.get("cloneSource") == "Qabthah1"
    assert got.gnc_draft.get("navigation", {}).get("backend") == "ekf15"
    assert got.mission_draft.get("missionType") != "STALE"


def test_reference_with_missing_rocket_fails_loud() -> None:
    """A deleted/renamed source rocket raises 409, not empty drafts."""
    now = scenarios._now()
    orphan = scenarios.Scenario(
        id="orphan-reference",
        name="Orphan",
        notes="",
        kind="catalog-reference",
        source_rocket_id="does_not_exist_rocket",
        locked=True,
        catalog_completeness=scenarios.CatalogCompleteness(ok=True, gaps=[]),
        created_at=now,
        updated_at=now,
        last_run_id=None,
        vehicle_draft={},
        mission_draft={},
        gnc_draft={},
        sim_draft=None,
    )
    scenarios._store_server_scenario(orphan)

    with pytest.raises(HTTPException) as caught:
        scenarios.get_scenario("orphan-reference")
    assert caught.value.status_code == 409
    assert caught.value.detail["reason"] == "source_rocket_missing"


def test_reference_scenario_block_projects_into_drafts() -> None:
    """J-CAT-LIVE §3.3 — Qabthah1's hand-authored `reference_scenario` block
    projects environment/constraints/success into the mission draft,
    tuning/sensors into the GNC draft, and sim_policy into the sim draft, so
    the locked wizard shows catalog values (not UI seeds)."""
    rec = _create_reference("Qabthah1")

    # Stage 4 — sim policy drives the locked preset-only run.
    assert rec.sim_draft is not None
    assert rec.sim_draft["config"]["dt_s"] == 0.01
    assert rec.sim_draft["config"]["end_time_s"] == 55.0
    assert "integrator" not in rec.sim_draft["config"]
    assert rec.sim_draft["runOverrides"]["successRadiusM"] == 100.0

    # Stage 2.7/2.8/2.9 — mission enrichment (camelCase wire shape).
    env = rec.mission_draft["environment"]
    assert env["atmosphere"] == "isa"
    assert env["windLayers"] == []  # calm reference, explicit empty
    # Explicit catalog authority: the user selected the sealed legacy Raj-v4
    # BL5T1 atmosphere for this reference. It must remain visible/editable after
    # a fork and must reach RunRequest unchanged.
    assert env["atmosphereProfileId"] == "raj_v4_bl5t1_legacy"
    con = rec.mission_draft["constraints"]
    assert con["geofence"]["max_altitude_m"] == 3500.0  # > 2566 m as-is apogee
    # J-QABTHAH1-MAXG-CONSISTENCY (Rule #18/#74) — raised 12 → 25 so the
    # Live-Lab g-load qualification threshold now covers the design's own
    # verified reference flight, whose direct-fin trajectory peaks at 18.79g.
    assert con["maxG"] == 25.0
    sa = rec.mission_draft["success"]
    assert sa["success"]["miss_distance_m"] == 100.0
    target = rec.mission_draft["target"]
    assert target["radius_m"] == 0.0
    assert target["cep_m"] == 100.0

    # Stage 3 — GNC sensor suite. Guidance is the verified M130-mirror
    # boost-alt-hold→pn-biased program (J-M130-SITE-ALT-FIX 2026-07-04,
    # re-measured HIT at the authored high-altitude Sanaa site; supersedes the
    # ballistic→pn loft of J-CAT-LIVE.GNC-VERIFY 2026-06-12), so there is no
    # standalone PN tuning block to project (guidance_tuning rides the program).
    assert "tuning" not in rec.gnc_draft
    program = rec.gnc_draft["guidance"]["program"]
    assert program[0]["lawId"] == "boost-alt-hold"
    assert program[0]["guard"] == "time_since_start"
    assert program[-1]["lawId"] == "pn-biased"
    # J-SENSORS-PERPHASE / library mode — 'realistic' is NOT a valid SensorMode;
    # the datasheet-backed mode is `library`, with real chip refs from the
    # hardware sensor library, plus the per-phase aiding schedule the engine's
    # SensorPhaseMask consumes (GPS off in boost, baro+mag off terminal).
    sensors = rec.gnc_draft["sensors"]
    assert sensors["mode"] == "library"
    assert sensors["imu"]["chipRef"] == "bmi088"
    assert sensors["gps"]["chipRef"] == "ublox-zed-f9p"
    assert sensors["noiseMultipliers"]["imu"] == 1.0
    assert sensors["perPhase"]["boost"]["gps"] is False
    assert sensors["perPhase"]["terminal"]["baro"] is False
    assert sensors["perPhase"]["coast"]["gps"] is True


def test_raj_fused_catalog_projects_its_native_runtime_authority() -> None:
    """A fused-reserve catalog must not be graded as a missing separated stack."""
    rec = _create_reference("rocket_canard_warhead_raj")

    assert rec.catalog_completeness is not None
    assert rec.catalog_completeness.ok is True
    assert rec.catalog_completeness.gaps == []
    assert rec.gnc_draft["gncMode"] == "fused-reserve"
    assert rec.gnc_draft["frgParams"] is None
    assert rec.mission_draft["environment"]["atmosphereProfileId"] == (
        "raj_v4_bl5t1_legacy"
    )
    assert rec.mission_draft["success"]["success"]["miss_distance_m"] == 100.0
    assert rec.mission_draft["launchSetup"]["elevation_deg"] == pytest.approx(70.0)
    assert rec.mission_draft["launchSetup"]["azimuth_deg"] == pytest.approx(
        67.29016577
    )
    assert rec.mission_draft["launchSetup"][
        "aiming_azimuth_offset_deg"
    ] == pytest.approx(0.202296)
    assert rec.sim_draft is not None
    assert rec.sim_draft["config"] == {
        "dt_s": 0.01,
        "end_time_s": 500.0,
        "history_min_dt": 0.05,
    }

    from m13_py.server import scenario_run_builder

    request = scenario_run_builder.build_run_request(rec)
    assert request.gnc_mode == "fused_reserve"
    assert request.frg_params is None
    assert request.atmosphere_profile_id == "raj_v4_bl5t1_legacy"
    assert request.geometry_override is None
    assert request.mass_override is None
    assert request.stages_override is None
    assert request.launch_heading_deg == pytest.approx(67.29016577 - 0.202296)
    assert request.dt == pytest.approx(0.01)
    assert request.duration == pytest.approx(500.0)
    assert request.history_min_dt == pytest.approx(0.05)


def test_m397_fused_catalog_is_complete_in_properties_and_scenario() -> None:
    """The library endpoint and scenario builder grade M397 identically."""
    props = rockets.get_properties("rocket_canard_warhead_mex397")
    rec = _create_reference("rocket_canard_warhead_mex397")

    assert props.catalog_completeness is not None
    assert props.catalog_completeness.ok is True
    assert props.catalog_completeness.gaps == []
    assert props.recommended_gnc is not None
    assert props.recommended_gnc.gnc_mode == "fused_reserve"
    assert rec.catalog_completeness is not None
    assert rec.catalog_completeness.model_dump() == (
        props.catalog_completeness.model_dump()
    )
    assert rec.gnc_draft["gncMode"] == "fused-reserve"
    assert rec.gnc_draft["frgParams"] is None


def test_catalog_completeness_consumers_share_one_evaluator_for_all_rockets() -> None:
    """Prevent properties/scenario drift for every discovered catalog asset."""
    for rocket_id, entry in rockets._catalog().items():
        raw = rockets._load_meta_block(entry.rocket_dir / "rocket_properties.yaml")
        properties = rockets.get_properties(rocket_id).catalog_completeness
        scenario_value = catalog_scenarios._catalog_completeness(raw)

        assert properties is not None, rocket_id
        assert scenario_value.model_dump() == properties.model_dump(), rocket_id


def test_project_environment_atmosphere_profile_resolution() -> None:
    """J-CAT-ATMOSPHERE-MATCH (Rule #101 / Rule #16 / Rule #37) — the projected
    mission environment declares the verified climatology so the operator run
    inherits it instead of auto-deriving a windy MSIS band from latitude.
    Precedence: an explicit ``atmosphere_profile_id`` wins; else the legacy
    calm ``atmosphere: isa`` reference maps to ``isa_standard``; a custom /
    absent atmosphere emits no profile (operator/latitude-derived, unchanged)."""
    proj = catalog_scenarios._project_environment

    # 1. explicit profile id wins (future catalog graded in a real climatology)
    out = proj({"environment": {"atmosphere": "isa",
                                "atmosphere_profile_id": "tropical_avg_solaravg"}})
    assert out is not None and out["atmosphereProfileId"] == "tropical_avg_solaravg"

    # 2. legacy calm ISA reference → isa_standard (the graded windless column)
    out = proj({"environment": {"atmosphere": "isa", "wind_layers": []}})
    assert out is not None and out["atmosphereProfileId"] == "isa_standard"

    # 3. custom atmosphere → no profile emitted (operator/latitude decides)
    out = proj({"environment": {"atmosphere": "custom"}})
    assert (out or {}).get("atmosphereProfileId") is None

    # 4. no atmosphere key → no profile emitted
    out = proj({"environment": {"wind_layers": []}})
    assert (out or {}).get("atmosphereProfileId") is None


def test_reference_run_uses_catalog_timing_and_system_integrator_policy() -> None:
    """J-CAT-LIVE — the locked Qabthah1 reference run consumes the catalog
    sim_policy timing, while the integrator remains the system default rather
    than catalog physics. Verified against the build_run_request path."""
    from m13_py.server import scenario_run_builder

    rec = _create_reference("Qabthah1")
    req = scenario_run_builder.build_run_request(rec)
    assert req.preset == "Qabthah1"
    assert req.dt == 0.01
    assert req.duration == 55.0
    assert req.integrator == "rk4"
    assert req.success_radius_m == 100.0
    assert req.target_radius_m is None


def test_locked_reference_run_wires_launch_and_target() -> None:
    """J-CAT-RUNTIME-WIRE — the locked reference run must wire the catalog's
    LAUNCH geometry and TARGET into the RunRequest, not just preset+sim. Pre-fix
    the locked path forwarded only preset+sim, so launch_pitch_deg defaulted to
    90 (vertical lob, ~18 m downrange) with target_pose=None. The catalog's
    validated engagement (J-M130-SITE-ALT-FIX 2026-07-04, superseding
    J-CAT-LIVE.GNC-VERIFY) is the M130-mirror 20° elevation loft —
    `elevation_deg` is degrees FROM HORIZONTAL and maps 1:1 onto
    launch_pitch_deg (J-LAUNCH-ELEVATION-UNIFY) — with a downrange target_pose
    at 3500 m."""
    from m13_py.server import scenario_run_builder

    rec = _create_reference("Qabthah1")
    req = scenario_run_builder.build_run_request(rec)
    # 20° elevation from horizontal → launch_pitch_deg 20 (NOT the default 90).
    assert req.launch_pitch_deg == 20.0
    # Relative 3.5 km target projected to a downrange target_pose (not None).
    assert req.target_pose is not None
    assert req.target_pose.position_ned[0] == 3500.0
    # SENSORS config must also reach the run (was dropped pre-fix → sensors=None
    # → near-ideal default nav). The estimator now consumes the catalog's real
    # noise model. A differential test proved this flips the outcome.
    assert req.sensors is not None
    assert req.sensors.mode == "library"
    # J-CAT-NAV-TUNING — the catalog-locked EKF tuning must reach the run wire
    # (was projected for display but silently dropped from the RunRequest —
    # the same defect class this test guards, Rule #99).
    assert req.navigation_params is not None
    assert req.navigation_params.ekf_q_diag == [0.05, 0.005, 0.0001, 0.000001]
    assert req.navigation_params.ekf_r_diag == [4.0, 0.04, 1.0]


def test_put_draft_on_catalog_reference_rejected() -> None:
    """Writing drafts onto a catalog-reference is rejected (no stored copy)."""
    created = _create_reference("Qabthah1")
    body = scenarios.ScenarioUpdate(vehicle_draft={"cloneSource": "hacked"})

    with pytest.raises(HTTPException) as caught:
        scenarios.update_scenario(created.id, body)
    assert caught.value.status_code == 409
    assert caught.value.detail["reason"] == "catalog_reference_locked"

    # The stored row is unchanged (still identity-only).
    with scenarios._store.lock:
        stored = scenarios._store.data[created.id]
    assert stored.vehicle_draft == {}
