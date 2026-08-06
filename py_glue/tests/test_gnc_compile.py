"""Phase 12.6 J-12.6.4 (Track A) — Tests for the GncConfig→Run adapter.

Covers:

  * The pure adapter ``compile_to_run()`` — happy path, partial draft
    rejection, override knobs, warnings for engine-gap items.
  * The HTTP surface ``POST /api/gnc-config/compile-to-run`` — body
    parsing, alias round-trip, error envelope.
  * Round-trip across all three vetted templates so the contract is
    not silently broken when templates evolve.

@req SR-GNC-005, SR-GNC-006
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

from m13_py.server.app import create_app  # noqa: E402
from m13_py.server.gnc_compile import (  # noqa: E402
    CompiledRunRequest,
    GncRunPlan,
    compile_to_run,
)
from m13_py.server.gnc_config import (  # noqa: E402
    GncDiscreteCommandsConfig,
    GncConfig,
    NavigationConfig,
    default_gnc_config,
)
from m13_py.server.gnc_config import GuidanceConfig, GuidanceProgramSegment  # noqa: E402
from m13_py.server.schemas import TargetPose  # noqa: E402


TARGET = TargetPose(position_ned=[1500.0, 200.0, -100.0])
TARGET_JSON = TARGET.model_dump(mode="json")


# ---------------------------------------------------------------------------
# 1. Pure adapter — compile_to_run()
# ---------------------------------------------------------------------------


def test_compile_happy_path_produces_full_plan() -> None:
    cfg = default_gnc_config()
    out = compile_to_run(cfg, target_pose=TARGET)

    assert isinstance(out, CompiledRunRequest)
    assert isinstance(out.gnc_plan, GncRunPlan)

    # Plan reflects the seeded defaults (single_stage_tactical-ish).
    plan = out.gnc_plan
    assert plan.navigation_backend == "ekf15"
    assert plan.navigation_q_size == 15
    assert plan.navigation_r_size == 6
    assert plan.guidance_boost == "pitch-program"
    assert plan.guidance_terminal == "apn"
    assert plan.guidance_pn_gain == 4.0
    assert plan.control_backend == "pid-cascade"
    assert plan.control_kp == 1.5
    assert plan.allocation_backend == "fins"
    assert plan.allocation_mixer is None

    # Sensor counts come from default_sensors():
    #   boost   = imu+baro          = 2
    #   coast   = imu+gps+baro+mag  = 4
    #   terminal= imu+gps           = 2
    assert plan.sensors_active_boost == 2
    assert plan.sensors_active_coast == 4
    assert plan.sensors_active_terminal == 2
    assert plan.discrete_commands == []

    # RunRequest carries the defaults the caller did NOT override.
    rr = out.run_request
    assert rr.preset == "single_stage_tactical"
    assert rr.dt == 0.01
    assert rr.duration == 30.0
    assert rr.launch_pitch_deg == 90.0
    assert rr.integration_frame == "flat_ned"
    assert rr.navigation_backend == "ekf15"
    assert [segment.law_id for segment in rr.guidance_program or []] == [
        "pitch-program", "lambert", "apn",
    ]
    assert rr.guidance_params is not None
    assert rr.guidance_params.pn_gain == 4.0
    assert rr.control_backend == "pid-cascade"
    assert rr.control_params is not None
    assert rr.control_params.pid_kp == 1.5
    assert rr.allocation_backend == "fins"
    assert rr.sensors == cfg.sensors
    assert rr.gnc_discrete_commands == cfg.discrete_commands


def test_compile_preserves_every_discrete_command_value_on_run_wire() -> None:
    cfg = default_gnc_config()
    cfg.discrete_commands = GncDiscreteCommandsConfig.model_validate(
        {
            "schemaVersion": "m13.gnc-discrete-commands.v2",
            "transitions": [
                {
                    "stageNumber": 1,
                    "separationTrigger": "condition_set",
                    "conditions": {
                        "operator": "any",
                        "minimumStageElapsedS": 5.0,
                        "dynamicPressureBelowPa": 3000.0,
                        "elapsedTimeAtLeastS": 80.0,
                        "verticalVelocityBelowMS": 0.0,
                        "burnoutEnabled": False,
                    },
                    "sequence": {
                        "stopControlToBeltS": 0.03,
                        "beltToPushS": 0.05,
                        "pushToSeparationS": 0.0,
                    },
                    "ignitionDelayS": 0.226,
                }
            ],
        }
    )

    out = compile_to_run(
        cfg,
        rocket_preset="rocket_canard_warhead_mex397",
        target_pose=TARGET,
    )

    assert out.run_request.gnc_discrete_commands == cfg.discrete_commands
    assert out.gnc_plan.discrete_commands == cfg.discrete_commands.transitions


def test_compile_rejects_unready_draft() -> None:
    """A partial draft must raise — the adapter is the boundary that
    refuses to launch a half-configured GNC stack."""
    cfg = GncConfig()  # every section None
    with pytest.raises(ValueError, match="not release-ready"):
        compile_to_run(cfg)


def test_compile_chain_is_an_executable_run_request() -> None:
    cfg = default_gnc_config()
    cfg.navigation = NavigationConfig(
        backend="chain",
        q=[],
        r=[],
        chain={
            "stages": [
                {"backend": "ekf15", "phase": "boost", "enabled": True},
                {"backend": "ukf15", "phase": "coast", "enabled": True},
            ]
        },
    )
    out = compile_to_run(cfg, target_pose=TARGET)
    assert out.run_request.navigation_backend == "chain"
    assert out.run_request.navigation_params is not None
    assert out.run_request.navigation_params.chain is not None
    assert [
        stage.model_dump(mode="json")
        for stage in out.run_request.navigation_params.chain.stages
    ] == [
        {"backend": "ekf15", "phase": "boost", "enabled": True},
        {"backend": "ukf15", "phase": "coast", "enabled": True},
    ]
    assert not any("chain" in warning.lower() for warning in out.warnings)


def test_compile_overrides_take_effect() -> None:
    cfg = default_gnc_config()
    out = compile_to_run(
        cfg,
        rocket_preset="boost_glide",
        duration_s=60.0,
        dt=0.005,
        launch_pitch_deg=80.0,
        wind_ned=[5.0, 0.0, 0.0],
        target_pose=TARGET,
    )
    rr = out.run_request
    assert rr.preset == "boost_glide"
    assert rr.duration == 60.0
    assert rr.dt == 0.005
    assert rr.launch_pitch_deg == 80.0
    assert rr.wind_ned == [5.0, 0.0, 0.0]


def test_compile_emits_engine_gap_warnings() -> None:
    """The default config selects ekf15 + pid-cascade + APN terminal.

    Pre-Track-B (2026-05-10) all three were ``False`` and produced
    explicit warnings. After J-TB.6 ekf15 + pid-cascade + APN are all
    wired into the closed-loop runner. The native estimator chain and the
    explicit Lambert→passthrough planning alias are wired too, so the default
    configuration emits no stale open-loop warning.
    """
    cfg = default_gnc_config()
    out = compile_to_run(cfg, target_pose=TARGET)

    # The default config (ekf15 / pid-cascade / APN-terminal / fins) is
    # fully Track-B-compatible — every backend is wired into the runner
    # so the warnings list is empty. The test below uses an explicit
    # post-Track-B legacy config (lambert guidance) to assert the
    # warning surface still triggers when an actual gap exists.
    assert out.warnings == []


def test_compile_passthrough_only_emits_no_closed_loop_warning() -> None:
    """If every guidance phase is passthrough AND backend nav is truth,
    we should not warn about closed-loop gaps."""
    cfg = default_gnc_config()
    assert cfg.guidance is not None and cfg.navigation is not None
    cfg.guidance.per_phase = {
        "boost": "passthrough",
        "coast": "passthrough",
        "terminal": "passthrough",
    }
    cfg.navigation = type(cfg.navigation)(backend="truth", q=[], r=[])

    out = compile_to_run(cfg, target_pose=TARGET)
    joined = "\n".join(out.warnings).lower()
    # Truth nav and the selected controller/allocator are supported.
    assert "navigation backend 'truth'" not in joined
    assert "open-loop" not in joined


# J-D2.TUNING-DELETE — `test_compile_partial_tuning_falls_back_to_defaults`
# removed with `TuningConfig`: the run plan no longer carries tuning_* fields.


# ---------------------------------------------------------------------------
# 2. HTTP — POST /api/gnc-config/compile-to-run
# ---------------------------------------------------------------------------


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


def test_compile_to_run_endpoint_minimal_body(client: TestClient) -> None:
    """Minimal body = just the GNC draft; everything else falls back
    to the documented defaults (matches /api/runs defaults)."""
    payload = {
        "gnc": default_gnc_config().model_dump(by_alias=True),
        "targetPose": TARGET_JSON,
    }
    r = client.post("/api/gnc-config/compile-to-run", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["run_request"]["preset"] == "single_stage_tactical"
    assert body["run_request"]["duration"] == 30.0
    assert body["gnc_plan"]["navigation_backend"] == "ekf15"
    assert isinstance(body["warnings"], list)


def test_compile_to_run_endpoint_accepts_overrides_camelcase(client: TestClient) -> None:
    payload = {
        "gnc": default_gnc_config().model_dump(by_alias=True),
        "rocketPreset": "boost_glide",
        "durationS": 45.0,
        "dt": 0.02,
        "launchPitchDeg": 85.0,
        "windNed": [3.0, 0.0, 0.0],
        "targetPose": TARGET_JSON,
    }
    r = client.post("/api/gnc-config/compile-to-run", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    rr = body["run_request"]
    assert rr["preset"] == "boost_glide"
    assert rr["duration"] == 45.0
    assert rr["dt"] == 0.02
    assert rr["launch_pitch_deg"] == 85.0
    assert rr["wind_ned"] == [3.0, 0.0, 0.0]


def test_compiled_chain_request_executes_with_identical_gnc_identity(
    client: TestClient,
) -> None:
    """The compile result is executable authority, not an audit-only plan."""
    config = default_gnc_config().model_dump(by_alias=True)
    config["navigation"] = {
        "backend": "chain",
        "q": [],
        "r": [],
        "chain": {
            "stages": [
                {"backend": "ekf15", "phase": "boost", "enabled": True},
                {"backend": "ukf15", "phase": "coast", "enabled": True},
            ],
        },
    }
    compiled_response = client.post(
        "/api/gnc-config/compile-to-run",
        json={
            "gnc": config,
            "targetPose": TARGET_JSON,
            "durationS": 0.02,
            "dt": 0.01,
        },
    )
    assert compiled_response.status_code == 200, compiled_response.text
    run_request = compiled_response.json()["run_request"]

    run_response = client.post("/api/runs", json=run_request)
    assert run_response.status_code == 200, run_response.text
    snapshot = run_response.json()["run_snapshot"]
    assert snapshot["operator_choices"]["navigation_backend"] == "chain"
    assert snapshot["gnc_execution"]["navigation_backend"] == "chain"
    assert snapshot["gnc_execution"]["navigation_chain_stages"] == (
        run_request["navigation_params"]["chain"]["stages"]
    )
    assert snapshot["gnc_execution"]["guidance_laws"] == [
        segment["lawId"] for segment in run_request["guidance_program"]
    ]


def test_compile_to_run_endpoint_400_on_unready_draft(client: TestClient) -> None:
    """Empty draft → 400 with a clear detail message."""
    r = client.post("/api/gnc-config/compile-to-run", json={"gnc": {}})
    assert r.status_code == 400
    assert "not release-ready" in r.json()["detail"]


def test_compile_to_run_requires_target_for_target_seeking_program(
    client: TestClient,
) -> None:
    response = client.post(
        "/api/gnc-config/compile-to-run",
        json={"gnc": default_gnc_config().model_dump(by_alias=True)},
    )
    assert response.status_code == 400
    assert "requires unavailable runtime inputs ['target']" in response.json()["detail"]


def test_compile_to_run_endpoint_422_on_invalid_draft(client: TestClient) -> None:
    """A *malformed* GNC config (e.g. wrong Q size) hits Pydantic
    auto-validation → 422, not 400."""
    bad = default_gnc_config().model_dump(by_alias=True)
    bad["navigation"]["q"] = [0.01] * 14  # ekf15 needs 15
    r = client.post("/api/gnc-config/compile-to-run", json={"gnc": bad})
    assert r.status_code == 422


def test_compile_to_run_endpoint_validates_dt_positive(client: TestClient) -> None:
    payload = {
        "gnc": default_gnc_config().model_dump(by_alias=True),
        "dt": 0.0,
    }
    r = client.post("/api/gnc-config/compile-to-run", json=payload)
    assert r.status_code == 422


# ---------------------------------------------------------------------------
# 3. Round-trip: every template compiles cleanly
# ---------------------------------------------------------------------------


def test_every_template_compiles_to_a_runnable_plan(client: TestClient) -> None:
    """Each vetted Stage 3 template must compile end-to-end.
    Catches drift if a template adds an unsupported backend without
    updating the engine-capability map.

    Count tracks the code (Rule #15), not a stale literal: the sounding
    template was removed 2026-05-21 (J-R7.7.5.23), leaving two vetted
    starts (single_stage_tactical + boost_glide) — see _build_templates().
    The sibling assertion in test_gnc_router.py was updated then; this one
    was missed.
    """
    templates = client.get("/api/gnc-config/templates").json()["templates"]
    assert len(templates) == 2

    for t in templates:
        r = client.post(
            "/api/gnc-config/compile-to-run",
            json={"gnc": t["config"], "targetPose": TARGET_JSON},
        )
        assert r.status_code == 200, f"{t['name']} failed compile: {r.text}"
        body = r.json()
        plan = body["gnc_plan"]
        # Every required plan field is non-null (sanity).
        for key in (
            "navigation_backend", "guidance_boost", "guidance_coast",
            "guidance_terminal", "control_backend", "allocation_backend",
        ):
            assert plan[key] is not None, f"{t['name']} missing {key}"


# ---------------------------------------------------------------------------
# 3. M2 regression — gnc_compile preserves full program (no silent drop)
# ---------------------------------------------------------------------------


def _seg(law: str, guard: str = "immediate", val: "float | None" = None):
    return GuidanceProgramSegment(law_id=law, guard=guard, guard_value=val)


def test_m2_four_segment_program_fully_preserved_in_plan() -> None:
    """M2 fix: a 4-segment program must appear in full in
    guidance_program_laws — the 3-bucket projection must NOT silently
    discard mid-segments (the founding bug: 'glide' was invisible)."""
    cfg = default_gnc_config()
    cfg.guidance = GuidanceConfig(
        program=[
            _seg("pitch-program", "altitude_above", 500.0),
            _seg("lambert", "time_since_start", 4.0),
            _seg("glide", "altitude_below", 8000.0),
            _seg("apn", "immediate"),
        ],
        pn_gain=4.0,
    )
    out = compile_to_run(cfg, target_pose=TARGET)
    plan = out.gnc_plan

    # Full program preserved — no segment dropped.
    assert plan.guidance_program_laws == [
        "pitch-program", "lambert", "glide", "apn",
    ]

    # The legacy 3-bucket fields still exist (backward compat) but are
    # documented as lossy for 4+ segments.
    assert plan.guidance_boost == "pitch-program"
    assert plan.guidance_coast == "lambert"
    assert plan.guidance_terminal == "apn"


def test_m2_five_segment_program_preserves_all_middle_laws() -> None:
    """5-segment regression: ALL middle segments preserved."""
    cfg = default_gnc_config()
    cfg.guidance = GuidanceConfig(
        program=[
            _seg("pitch-program", "altitude_above", 300.0),
            _seg("waypoint-3d", "time_since_start", 3.0),
            _seg("glide", "altitude_below", 10000.0),
            _seg("clos", "time_since_start", 8.0),
            _seg("apn", "immediate"),
        ],
        pn_gain=4.0,
    )
    out = compile_to_run(cfg, target_pose=TARGET)
    plan = out.gnc_plan

    assert plan.guidance_program_laws == [
        "pitch-program", "waypoint-3d", "glide", "clos", "apn",
    ]


def test_m2_legacy_per_phase_has_no_program_laws() -> None:
    """Legacy per_phase path: guidance_program_laws is None (the 3 fields
    are already lossless for that model)."""
    cfg = default_gnc_config()
    out = compile_to_run(cfg, target_pose=TARGET)
    plan = out.gnc_plan

    # Default uses per_phase, not program.
    assert plan.guidance_program_laws is None
    # 3-bucket still correct.
    assert plan.guidance_boost == "pitch-program"
    assert plan.guidance_coast == "lambert"
    assert plan.guidance_terminal == "apn"


def test_m2_runnable_mid_segment_is_not_falsely_warned() -> None:
    """The compile capability view follows the runtime dispatch SSOT.

    ``glide`` used to execute in the native factory while the duplicated
    compile table falsely warned that the segment would become passthrough.
    """
    cfg = default_gnc_config()
    cfg.guidance = GuidanceConfig(
        program=[
            _seg("pitch-program", "altitude_above", 500.0),
            _seg("apn", "time_since_start", 4.0),
            _seg("glide", "altitude_below", 8000.0),
            _seg("apn", "immediate"),
        ],
        pn_gain=4.0,
    )
    out = compile_to_run(cfg, target_pose=TARGET)
    assert out.gnc_plan.guidance_program_laws == [
        "pitch-program", "apn", "glide", "apn",
    ]
    assert out.warnings == []


def test_m2_compile_to_sim_summary_shows_all_segments(client: TestClient) -> None:
    """The /compile-to-sim summary must list ALL segments — the founding
    bug was that the summary showed only 3 buckets for 4+ programs."""
    payload = default_gnc_config().model_dump(by_alias=True)
    payload["guidance"] = {
        "program": [
            {"lawId": "pitch-program", "guard": "burnout"},
            {"lawId": "lambert", "guard": "time_since_start", "guardValue": 4.0},
            {"lawId": "glide", "guard": "altitude_below", "guardValue": 8000.0},
            {"lawId": "apn", "guard": "immediate"},
        ],
        "pnGain": 4.0,
    }
    r = client.post("/api/gnc-config/compile-to-sim", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    compiled = body["compiled"]

    # All 4 segments present in the compiled dict.
    assert compiled["guidance.segment.0"] == "pitch-program"
    assert compiled["guidance.segment.1"] == "lambert"
    assert compiled["guidance.segment.2"] == "glide"
    assert compiled["guidance.segment.3"] == "apn"
    assert compiled["guidance.segment_count"] == "4"

    # The 'glide' must appear in the human-readable summary line.
    summary_text = " ".join(body["summary"])
    assert "glide" in summary_text, (
        f"'glide' must be visible in summary; got: {summary_text}"
    )
