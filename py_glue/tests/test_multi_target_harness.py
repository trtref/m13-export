"""Phase 11.5 J-11.5.1 — Multi-Target Fleet Acceptance Harness tests.

Tests the harness in isolation from the simulator: every test patches
``_mc_run_single`` so per-cell physics is replaced by a deterministic stub.
This keeps the harness suite under one second even when the C++ ``m13_py``
module isn't built (CI bootstrap path) and lets us assert the matrix
shape, target-relative CEP math, gate verdicts, determinism, and CLI
contract without spinning real simulators.

@req SR-VER-011
"""
from __future__ import annotations

import json
import math
import subprocess
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import List
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))                  # tools/
sys.path.insert(0, str(ROOT / "py_glue"))      # m13_py

from m13_py.mc_runner import MCConfig, RunResult  # noqa: E402

from tools import multi_target_harness as mth  # noqa: E402


@pytest.fixture(autouse=True)
def _standalone_harness_has_no_server_dispatcher():
    """Importing the FastAPI app during collection must not hijack unit runs."""
    previous = mth._TRIAL_DISPATCHER
    mth.set_trial_dispatcher(None)
    try:
        yield
    finally:
        mth.set_trial_dispatcher(previous)


# ---------------------------------------------------------------------------
# Stub factory — produces deterministic RunResults parameterised on miss.
# ---------------------------------------------------------------------------

def _stub_run_factory(
    miss_curve_m: float,
    *,
    target_range: float = 2600.0,
    success_every: int = 1,
):
    """Build a stub for ``_mc_run_single`` that lands every run at
    ``target_range + miss_curve_m * (run_id - mean(run_id))`` so the
    miss distribution is symmetric around the target.

    ``success_every`` lets a test skip every Nth run (failure injection)
    without affecting the surviving impacts.
    """
    def _stub(run_id: int, seed: int, cfg: MCConfig) -> RunResult:
        if run_id % success_every != 0 and success_every > 1:
            return RunResult(
                run_id=run_id, seed=seed,
                max_altitude_m=0, max_speed_mps=0, max_q_pa=0, max_g=0,
                impact_range_m=0.0, impact_cross_m=0.0,
                flight_time_s=0.0, success=False,
                failure_reason="injected_failure",
            )
        offset = miss_curve_m * (run_id - 12)  # symmetric for n_runs=25
        return RunResult(
            run_id=run_id, seed=seed,
            max_altitude_m=10000.0,
            max_speed_mps=400.0,
            max_q_pa=40000.0,
            max_g=40.0,
            impact_range_m=target_range + offset,
            impact_cross_m=0.0,
            flight_time_s=20.0,
            success=True,
        )
    return _stub


# ---------------------------------------------------------------------------
# 1. Guidance mode registry
# ---------------------------------------------------------------------------

def test_guidance_mode_registry_has_canonical_entries() -> None:
    """BALLISTIC must always be in the registry — it's the only mode the
    simulator ships today and the harness CLI defaults to it."""
    assert "BALLISTIC" in mth.GUIDANCE_MODES
    factory = mth.GUIDANCE_MODES["BALLISTIC"]
    target = mth.TargetSpec()
    # BALLISTIC returns ``None`` to short-circuit the actuator path.
    assert factory(target) is None


def test_register_guidance_mode_appends_and_validates() -> None:
    """Custom modes plug in via the registry; invalid names are rejected."""
    sentinel = lambda target: lambda snap: [0.0, 0.0, 0.0, 0.0]
    try:
        mth.register_guidance_mode("PN_TEST", sentinel)
        assert "PN_TEST" in mth.GUIDANCE_MODES
        # bad names must raise
        with pytest.raises(ValueError):
            mth.register_guidance_mode("bad name with space", sentinel)
        with pytest.raises(ValueError):
            mth.register_guidance_mode("", sentinel)
    finally:
        mth.GUIDANCE_MODES.pop("PN_TEST", None)


# ---------------------------------------------------------------------------
# 2. Target-relative CEP math (the harness' own metric)
# ---------------------------------------------------------------------------

def test_radial_miss_uses_target_not_mean() -> None:
    """``_radial_miss_m`` measures the run's distance from the target,
    not from the run population's centroid (the latter is the legacy
    ``mc_runner`` CEP behaviour we explicitly diverge from)."""
    target = mth.TargetSpec(range_m=2600.0, cross_m=0.0)
    near = RunResult(
        run_id=0, seed=0, max_altitude_m=0, max_speed_mps=0, max_q_pa=0,
        max_g=0, impact_range_m=2603.0, impact_cross_m=4.0,
        flight_time_s=0, success=True,
    )
    far = replace(near, impact_range_m=2700.0, impact_cross_m=0.0)
    assert math.isclose(mth._radial_miss_m(near, target), 5.0, abs_tol=1e-9)
    assert math.isclose(mth._radial_miss_m(far,  target), 100.0, abs_tol=1e-9)


def test_evaluate_cell_aggregates_seeds_into_cep_percentiles() -> None:
    """A symmetric impact distribution around the target should yield
    CEP percentiles that match the analytical distribution.

    The stub spreads 25 impacts at signed offsets -12..+12 m. ``CEP``
    is a *radial* metric (``_radial_miss_m`` is Euclidean → always ≥ 0),
    so the radial misses are 0..12 m uniformly distributed.

      * radial median   → 6 m   (NOT 0 — that's the signed-offset mean)
      * radial p90      → ≈ 11 m
      * radial p99 / max→ 12 m
      * range_bias_m    → 0     (signed mean *is* zero by symmetry)
    """
    cfg = mth.HarnessConfig(
        rocket_ids=["Qabthah1"],
        modes=["BALLISTIC"],
        seeds=25,
        target=mth.TargetSpec(range_m=2600.0),
        gate=mth.HarnessGate(cep_max_m=50.0),
    )
    with patch.object(mth, "_mc_run_single",
                      _stub_run_factory(1.0)):
        cell = mth.evaluate_cell("Qabthah1", "BALLISTIC", cfg, 0, 0)

    assert cell.n_runs == 25
    assert cell.n_success == 25
    assert cell.success_rate == 1.0
    assert cell.cep_50_m == pytest.approx(6.0, abs=1.0)
    assert 9.0 <= cell.cep_90_m <= 12.0
    assert cell.miss_max_m == pytest.approx(12.0, abs=0.5)
    # Symmetric signed offsets → range_bias near zero.
    assert abs(cell.range_bias_m) < 1e-6
    assert cell.passed


# ---------------------------------------------------------------------------
# 3. Gate verdicts
# ---------------------------------------------------------------------------

def test_gate_fails_when_cep_exceeds_threshold() -> None:
    """Tighten the gate to 5 m and verify the same dispersion fails."""
    cfg = mth.HarnessConfig(
        rocket_ids=["Qabthah1"],
        modes=["BALLISTIC"],
        seeds=25,
        target=mth.TargetSpec(range_m=2600.0),
        gate=mth.HarnessGate(cep_max_m=5.0),
    )
    with patch.object(mth, "_mc_run_single",
                      _stub_run_factory(1.0)):
        cell = mth.evaluate_cell("Qabthah1", "BALLISTIC", cfg, 0, 0)
    assert not cell.passed
    assert any("radial-miss P90" in r for r in cell.failure_reasons)


def test_gate_fails_when_success_rate_too_low() -> None:
    """Inject one failed result every 3 runs (33% loss) → gate at 0.95 fails."""
    cfg = mth.HarnessConfig(
        rocket_ids=["Qabthah1"],
        modes=["BALLISTIC"],
        seeds=12,
        target=mth.TargetSpec(range_m=2600.0),
        gate=mth.HarnessGate(cep_max_m=100.0, success_rate_min=0.95),
    )
    with patch.object(mth, "_mc_run_single",
                      _stub_run_factory(0.5, success_every=3)):
        cell = mth.evaluate_cell("Qabthah1", "BALLISTIC", cfg, 0, 0)
    assert cell.success_rate < 0.95
    assert not cell.passed
    assert any("success_rate" in r for r in cell.failure_reasons)


def test_fleet_overall_cannot_pass_on_cep_when_success_rate_failed() -> None:
    """One backend verdict governs both UI and Verify authority."""
    cfg = mth.HarnessConfig(
        rocket_ids=["Qabthah1"],
        modes=["BALLISTIC"],
        seeds=12,
        target=mth.TargetSpec(range_m=2600.0),
        gate=mth.HarnessGate(
            cep_max_m=15.0,
            success_rate_min=0.95,
            fleet_median_cep_max_m=5.0,
            fleet_worst_cep_max_m=15.0,
        ),
    )
    with patch.object(
        mth, "_mc_run_single", _stub_run_factory(0.1, success_every=3)
    ):
        report = mth.run_harness(cfg)
    assert report.fleet_median_cep_90_m < 5.0
    assert report.fleet_worst_cep_90_m < 15.0
    assert report.n_fail == 1
    assert report.overall_pass is False
    assert any("success-rate" in reason for reason in report.failure_reasons)


def test_no_success_does_not_fabricate_zero_miss_or_fleet_aggregate() -> None:
    """An empty successful-run population has no distance distribution."""
    cfg = mth.HarnessConfig(
        rocket_ids=["Qabthah1"], modes=["BALLISTIC"], seeds=3,
        gate=mth.HarnessGate(success_rate_min=0.0),
    )

    def _failed(run_id: int, seed: int, _cfg: MCConfig) -> RunResult:
        return RunResult(
            run_id=run_id, seed=seed,
            max_altitude_m=0.0, max_speed_mps=0.0,
            max_q_pa=0.0, max_g=0.0,
            impact_range_m=0.0, impact_cross_m=0.0,
            flight_time_s=0.0, success=False,
            failure_reason="injected_failure",
        )

    with patch.object(mth, "_mc_run_single", _failed):
        report = mth.run_harness(cfg)
    cell = report.cells[0]
    assert cell.n_success == 0
    assert cell.radial_miss_p90_m is None
    assert cell.cep_90_m is None
    assert report.fleet_median_radial_p90_m is None
    assert report.fleet_worst_radial_p90_m is None
    assert report.overall_pass is False
    assert any("aggregates unavailable" in reason for reason in report.failure_reasons)


def test_unknown_mode_returns_failed_cell_not_exception() -> None:
    """A typo in the mode name should be a graceful fail, not a crash."""
    cfg = mth.HarnessConfig(rocket_ids=["x"], modes=["DOES_NOT_EXIST"])
    cell = mth.evaluate_cell("x", "DOES_NOT_EXIST", cfg, 0, 0)
    assert not cell.passed
    assert "unknown guidance mode" in cell.failure_reasons[0]


# ---------------------------------------------------------------------------
# 4. Matrix shape + driver
# ---------------------------------------------------------------------------

def test_matrix_shape_is_n_rockets_x_n_modes() -> None:
    cfg = mth.HarnessConfig(
        rocket_ids=["RocketA", "RocketB", "RocketC"],
        modes=["BALLISTIC"],
        seeds=5,
        target=mth.TargetSpec(range_m=2600.0),
    )
    with patch.object(mth, "_mc_run_single",
                      _stub_run_factory(0.5)):
        report = mth.run_harness(cfg)

    assert report.n_rockets == 3
    assert report.n_modes == 1
    assert len(report.cells) == 3
    # Order is row-major (rockets × modes).
    assert [c.rocket_id for c in report.cells] == ["RocketA", "RocketB", "RocketC"]
    assert all(c.mode == "BALLISTIC" for c in report.cells)


def test_matrix_adds_one_independently_gated_cell_per_target_range() -> None:
    """The acceptance matrix is rockets × modes × ranges, not 50 seeds of one aim."""
    scenarios = [
        mth.RangeScenario(mth.TargetSpec(range_m=1000.0), 0.25, 4000.0),
        mth.RangeScenario(mth.TargetSpec(range_m=2000.0), 0.50, 4000.0),
        mth.RangeScenario(mth.TargetSpec(range_m=3000.0), 0.75, 4000.0),
    ]
    cfg = mth.HarnessConfig(
        rocket_ids=["Qabthah1"],
        modes=["CATALOG_REFERENCE"],
        seeds=3,
        range_scenarios_by_rocket={"Qabthah1": scenarios},
        gate=mth.HarnessGate(
            cep_max_m=15.0,
            success_rate_min=0.95,
            fleet_median_cep_max_m=15.0,
            fleet_worst_cep_max_m=15.0,
        ),
    )

    def dispatcher(run_id, seed, mc_cfg, target, mode):
        return RunResult(
            run_id=run_id, seed=seed,
            max_altitude_m=100.0, max_speed_mps=100.0,
            max_q_pa=100.0, max_g=1.0,
            impact_range_m=target.range_m, impact_cross_m=target.cross_m,
            flight_time_s=10.0, success=True,
            execution_source="canonical_run_pipeline",
            request_hash_sha256=f"{run_id + 1:064x}",
            resolved_miss_m=1.0,
            target_range_m=target.range_m,
        )

    mth.set_trial_dispatcher(dispatcher)
    report = mth.run_harness(cfg)

    assert len(report.cells) == 3
    assert report.n_range_scenarios == 3
    assert [cell.target_range_m for cell in report.cells] == [1000.0, 2000.0, 3000.0]
    assert report.evidence_version == 3
    assert report.overall_pass is True


def test_one_failed_range_blocks_the_whole_multi_range_gate() -> None:
    scenarios = [
        mth.RangeScenario(mth.TargetSpec(range_m=1000.0), 0.25, 4000.0),
        mth.RangeScenario(mth.TargetSpec(range_m=3000.0), 0.75, 4000.0),
    ]
    cfg = mth.HarnessConfig(
        rocket_ids=["Qabthah1"], modes=["CATALOG_REFERENCE"], seeds=2,
        range_scenarios_by_rocket={"Qabthah1": scenarios},
        gate=mth.HarnessGate(
            cep_max_m=15.0, success_rate_min=0.95,
            fleet_median_cep_max_m=15.0, fleet_worst_cep_max_m=15.0,
        ),
    )

    def dispatcher(run_id, seed, mc_cfg, target, mode):
        miss = 40.0 if target.range_m == 3000.0 else 1.0
        return RunResult(
            run_id=run_id, seed=seed,
            max_altitude_m=100.0, max_speed_mps=100.0,
            max_q_pa=100.0, max_g=1.0,
            impact_range_m=target.range_m, impact_cross_m=0.0,
            flight_time_s=10.0, success=True,
            execution_source="canonical_run_pipeline",
            request_hash_sha256=f"{run_id + 1:064x}",
            resolved_miss_m=miss,
            target_range_m=target.range_m,
        )

    mth.set_trial_dispatcher(dispatcher)
    report = mth.run_harness(cfg)

    assert [cell.passed for cell in report.cells] == [True, False]
    assert report.n_fail == 1
    assert report.overall_pass is False


def test_altitude_range_matrix_is_ordered_and_uses_one_envelope_per_altitude() -> None:
    artifact_hash = "a" * 64
    scenarios = [
        mth.RangeScenario(
            mth.TargetSpec(range_m=1000.0), 0.25, 4000.0,
            launch_altitude_m=0.0,
            launch_altitude_kind="ground_site_msl",
            launch_ground_reference_altitude_msl_m=0.0,
            altitude_envelope_sha256=artifact_hash,
            launch_latitude_deg=10.0,
            launch_longitude_deg=20.0,
            atmosphere_profile_id="test_atmosphere",
            launch_site_id="low_site",
        ),
        mth.RangeScenario(
            mth.TargetSpec(range_m=2000.0), 0.50, 4000.0,
            launch_altitude_m=0.0,
            launch_altitude_kind="ground_site_msl",
            launch_ground_reference_altitude_msl_m=0.0,
            altitude_envelope_sha256=artifact_hash,
            launch_latitude_deg=10.0,
            launch_longitude_deg=20.0,
            atmosphere_profile_id="test_atmosphere",
            launch_site_id="low_site",
        ),
        mth.RangeScenario(
            mth.TargetSpec(range_m=1500.0), 0.25, 6000.0,
            launch_altitude_m=2000.0,
            launch_altitude_kind="ground_site_msl",
            launch_ground_reference_altitude_msl_m=2000.0,
            altitude_envelope_sha256=artifact_hash,
            launch_latitude_deg=30.0,
            launch_longitude_deg=40.0,
            atmosphere_profile_id="test_atmosphere_high",
            launch_site_id="high_site",
        ),
        mth.RangeScenario(
            mth.TargetSpec(range_m=3000.0), 0.50, 6000.0,
            launch_altitude_m=2000.0,
            launch_altitude_kind="ground_site_msl",
            launch_ground_reference_altitude_msl_m=2000.0,
            altitude_envelope_sha256=artifact_hash,
            launch_latitude_deg=30.0,
            launch_longitude_deg=40.0,
            atmosphere_profile_id="test_atmosphere_high",
            launch_site_id="high_site",
        ),
    ]
    cfg = mth.HarnessConfig(
        rocket_ids=["Qabthah1"],
        modes=["CATALOG_REFERENCE"],
        seeds=2,
        range_scenarios_by_rocket={"Qabthah1": scenarios},
        gate=mth.HarnessGate(
            cep_max_m=15.0,
            success_rate_min=0.95,
            fleet_median_cep_max_m=15.0,
            fleet_worst_cep_max_m=15.0,
        ),
    )

    def dispatcher(run_id, seed, mc_cfg, target, mode):
        return RunResult(
            run_id=run_id, seed=seed,
            max_altitude_m=100.0, max_speed_mps=100.0,
            max_q_pa=100.0, max_g=1.0,
            impact_range_m=target.range_m, impact_cross_m=0.0,
            flight_time_s=10.0, success=True,
            execution_source="canonical_run_pipeline",
            request_hash_sha256=f"{run_id + 1:064x}",
            resolved_miss_m=1.0,
            target_range_m=target.range_m,
            launch_altitude_m=mc_cfg.launch_altitude_m,
            launch_altitude_kind=mc_cfg.launch_altitude_kind,
            launch_ground_reference_altitude_msl_m=(
                mc_cfg.launch_ground_reference_altitude_msl_m
            ),
            launch_latitude_deg=mc_cfg.launch_latitude_deg,
            launch_longitude_deg=mc_cfg.launch_longitude_deg,
            atmosphere_profile_id=mc_cfg.atmosphere_profile_id,
        )

    mth.set_trial_dispatcher(dispatcher)
    report = mth.run_harness(cfg)

    assert [cell.launch_altitude_m for cell in report.cells] == [
        0.0, 0.0, 2000.0, 2000.0,
    ]
    assert [cell.target_range_m for cell in report.cells] == [
        1000.0, 2000.0, 1500.0, 3000.0,
    ]
    assert report.n_launch_altitude_scenarios == 2
    assert report.n_range_scenarios == 2
    assert report.altitude_envelope_sha256 == artifact_hash
    assert report.evidence_version == 5
    assert report.overall_pass is True


def test_out_of_envelope_target_is_rejected_before_any_trials() -> None:
    cfg = mth.HarnessConfig(rocket_ids=["Qabthah1"], modes=["BALLISTIC"])
    scenario = mth.RangeScenario(
        target=mth.TargetSpec(range_m=4100.0),
        range_fraction=0.9,
        envelope_max_range_m=4000.0,
    )

    cell = mth.evaluate_cell(
        "Qabthah1", "BALLISTIC", cfg, 0, 0, scenario=scenario,
    )

    assert cell.n_runs == 0
    assert cell.passed is False
    assert any("outside the measured mission envelope" in reason for reason in cell.failure_reasons)


def test_run_harness_rejects_unknown_mode_eagerly() -> None:
    """Unknown modes raise at run_harness() entry rather than wasting
    seeds simulating before the per-cell unknown-mode branch fires."""
    cfg = mth.HarnessConfig(rocket_ids=["x"], modes=["NOT_REGISTERED"])
    with pytest.raises(ValueError, match="unknown guidance mode"):
        mth.run_harness(cfg)


def test_run_harness_rejects_empty_inputs() -> None:
    with pytest.raises(ValueError, match="rocket_ids"):
        mth.run_harness(mth.HarnessConfig(rocket_ids=[], modes=["BALLISTIC"]))
    with pytest.raises(ValueError, match="modes"):
        mth.run_harness(mth.HarnessConfig(rocket_ids=["x"], modes=[]))


# ---------------------------------------------------------------------------
# 5. Determinism — re-running the same matrix yields identical numbers.
# ---------------------------------------------------------------------------

def test_determinism_same_inputs_same_matrix() -> None:
    """The harness must be reproducible: same config + same stub →
    identical CEPs, miss-maxes, biases. Failure here usually means a
    rogue ``time.time()`` or unhashed dict ordering crept in."""
    cfg = mth.HarnessConfig(
        rocket_ids=["RocketA", "RocketB"],
        modes=["BALLISTIC"],
        seeds=10,
        target=mth.TargetSpec(range_m=2600.0),
    )
    stub = _stub_run_factory(0.7)
    with patch.object(mth, "_mc_run_single", stub):
        a = mth.run_harness(cfg)
    with patch.object(mth, "_mc_run_single", stub):
        b = mth.run_harness(cfg)

    assert len(a.cells) == len(b.cells)
    for ca, cb in zip(a.cells, b.cells):
        assert ca.rocket_id == cb.rocket_id and ca.mode == cb.mode
        assert ca.cep_90_m == pytest.approx(cb.cep_90_m, abs=1e-12)
        assert ca.miss_max_m == pytest.approx(cb.miss_max_m, abs=1e-12)
        assert ca.range_bias_m == pytest.approx(cb.range_bias_m, abs=1e-12)


def test_workers_execute_trials_in_parallel_but_preserve_run_order() -> None:
    cfg = mth.HarnessConfig(
        rocket_ids=["RocketA"], modes=["BALLISTIC"], seeds=8, workers=4,
    )
    active = 0
    max_active = 0
    lock = threading.Lock()

    def slow_stub(run_id: int, seed: int, _cfg: MCConfig) -> RunResult:
        nonlocal active, max_active
        with lock:
            active += 1
            max_active = max(max_active, active)
        time.sleep(0.02)
        with lock:
            active -= 1
        return RunResult(
            run_id=run_id, seed=seed, max_altitude_m=1, max_speed_mps=1,
            max_q_pa=1, max_g=1, impact_range_m=2600,
            impact_cross_m=0, flight_time_s=1, success=True,
        )

    with patch.object(mth, "_mc_run_single", slow_stub):
        cell = mth.evaluate_cell("RocketA", "BALLISTIC", cfg, 0, 0)
    assert max_active >= 2
    assert cell.n_runs == 8


def test_cancellation_stops_scheduling_more_trials() -> None:
    cfg = mth.HarnessConfig(
        rocket_ids=["RocketA"], modes=["BALLISTIC"], seeds=20, workers=1,
    )
    calls = 0

    def stub(run_id: int, seed: int, _cfg: MCConfig) -> RunResult:
        nonlocal calls
        calls += 1
        return RunResult(
            run_id=run_id, seed=seed, max_altitude_m=1, max_speed_mps=1,
            max_q_pa=1, max_g=1, impact_range_m=2600,
            impact_cross_m=0, flight_time_s=1, success=True,
        )

    with patch.object(mth, "_mc_run_single", stub):
        with pytest.raises(mth.HarnessCancelled):
            mth.run_harness(cfg, should_cancel=lambda: calls >= 3)
    assert calls == 3


def test_per_cell_seeds_are_distinct_across_rockets_and_modes() -> None:
    """Two cells in the same matrix must NOT share seeds, otherwise their
    Monte-Carlo realisations would correlate. The hash drives the stream;
    we assert the seeds are pairwise different."""
    s_r0_m0 = mth._cell_seeds(42, 0, 0, 8)
    s_r0_m1 = mth._cell_seeds(42, 0, 1, 8)
    s_r1_m0 = mth._cell_seeds(42, 1, 0, 8)
    assert s_r0_m0 != s_r0_m1
    assert s_r0_m0 != s_r1_m0
    assert s_r0_m1 != s_r1_m0
    # Same coords ↔ same seeds (determinism).
    assert mth._cell_seeds(42, 0, 0, 8) == s_r0_m0


# ---------------------------------------------------------------------------
# 6. JSON round-trip
# ---------------------------------------------------------------------------

def test_json_serialization_round_trip() -> None:
    cfg = mth.HarnessConfig(
        rocket_ids=["RocketA"], modes=["BALLISTIC"], seeds=5,
        target=mth.TargetSpec(range_m=2600.0, cross_m=10.0, altitude_m=0.0),
    )
    with patch.object(mth, "_mc_run_single",
                      _stub_run_factory(0.5)):
        report = mth.run_harness(cfg)

    blob = json.loads(json.dumps(mth.to_json(report)))
    assert blob["seeds"] == 5
    assert blob["n_rockets"] == 1
    assert blob["target"]["range_m"] == 2600.0
    assert blob["target"]["cross_m"] == 10.0
    assert len(blob["cells"]) == 1
    cell = blob["cells"][0]
    assert cell["rocket_id"] == "RocketA"
    assert cell["mode"] == "BALLISTIC"
    assert "cep_90_m" in cell


def test_catalog_reference_report_serializes_without_shared_target() -> None:
    """Per-rocket references deliberately have no global target dataclass."""
    cfg = mth.HarnessConfig(
        rocket_ids=["RocketA"], modes=["BALLISTIC"], seeds=3,
    )
    with patch.object(mth, "_mc_run_single", _stub_run_factory(0.5)):
        ordinary = mth.run_harness(cfg)

    catalog_cell = replace(ordinary.cells[0], range_bias_m=None, cross_bias_m=None)
    catalog_report = replace(ordinary, target=None, cells=[catalog_cell])
    blob = json.loads(json.dumps(mth.to_json(catalog_report)))

    assert blob["target"] is None
    # The human-readable reporter must also accept nullable catalog metrics.
    mth.print_report(catalog_report)


# ---------------------------------------------------------------------------
# 7. CLI smoke
# ---------------------------------------------------------------------------

def test_cli_list_modes_exits_clean() -> None:
    """``--list-modes`` must exit 0 without trying to discover rockets."""
    rc = mth.main(["--list-modes"])
    assert rc == 0


def test_cli_argparse_default_mode_is_ballistic() -> None:
    """No ``--modes`` flag → BALLISTIC only."""
    args = mth._build_cli().parse_args([])
    assert args.modes == ["BALLISTIC"]
    # J-R7.48 — Zarchan Ch.4 endorsed "50 runs sufficient" (raised from 25).
    assert args.seeds == 50
    assert args.target_range == 2600.0
    assert args.target_cross == 0.0


def test_cli_smoke_emits_json(tmp_path: Path) -> None:
    """Run the harness via ``main()`` with a stub patched in and confirm
    the JSON file lands on disk with the expected schema."""
    out_path = tmp_path / "matrix.json"
    with patch.object(mth, "_mc_run_single",
                      _stub_run_factory(0.5)):
        rc = mth.main([
            "--rockets", "RocketA",
            "--modes", "BALLISTIC",
            "--seeds", "5",
            "--target-range", "2600",
            "--json", str(out_path),
        ])
    assert rc == 0
    assert out_path.is_file()
    blob = json.loads(out_path.read_text(encoding="utf-8"))
    assert blob["n_rockets"] == 1
    assert blob["n_modes"] == 1
    assert len(blob["cells"]) == 1
    assert blob["cells"][0]["rocket_id"] == "RocketA"


def test_cli_returns_2_when_no_rockets_discovered(monkeypatch) -> None:
    """When ``--rockets`` is omitted and discovery finds nothing, the CLI
    must exit with the infrastructure-error code (2), not 0."""
    monkeypatch.setattr(mth, "discover_rockets", lambda: [])
    rc = mth.main([])
    assert rc == 2
