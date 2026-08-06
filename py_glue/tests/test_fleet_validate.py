#!/usr/bin/env python3
"""Phase 3.5.14 — Fleet Monte-Carlo validation harness tests.

Exercises `m13_py.fleet_validate` against the (synthetic) MC backend
so it runs cheaply in CI without invoking the full C++ simulator.
"""
from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import pytest

from m13_py import fleet_validate                                # noqa: E402
from m13_py.fleet_validate import (                               # noqa: E402
    FleetGate,
    RocketResult,
    discover_presets,
    evaluate_rocket,
    run_fleet_validation,
)
from m13_py.mc_runner import MCConfig, MCReport                   # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def _fake_report(cep_90: float, success_rate: float = 0.99,
                 max_q_p99: float = 1e5, max_g_p99: float = 10.0) -> MCReport:
    return MCReport(
        n_runs=100,
        n_success=int(100 * success_rate),
        success_rate=success_rate,
        cep_50_m=cep_90 * 0.5,
        cep_90_m=cep_90,
        cep_99_m=cep_90 * 1.2,
        max_altitude_p99_m=8500.0,
        max_q_p99_pa=max_q_p99,
        max_g_p99=max_g_p99,
        abort_rate_by_cause={},
        wall_time_s=0.1,
        runs=[],
    )


# ---------------------------------------------------------------------------
# discover_presets
# ---------------------------------------------------------------------------

def test_discover_presets_returns_non_empty():
    presets = discover_presets()
    assert isinstance(presets, list)
    # The server ships with at least two rockets today.
    assert len(presets) >= 1


# ---------------------------------------------------------------------------
# evaluate_rocket — gate verdict logic
# ---------------------------------------------------------------------------

def test_evaluate_rocket_passes_when_cep_within_budget():
    cfg = MCConfig(preset="single_stage_tactical", n_runs=50, seed=42, workers=1)
    with patch.object(fleet_validate, "run_mc_campaign",
                       return_value=_fake_report(cep_90=80.0)):
        r = evaluate_rocket("single_stage_tactical", cfg, FleetGate())
    assert r.passed is True
    assert r.failure_reasons == []


def test_evaluate_rocket_fails_on_cep():
    cfg = MCConfig(preset="single_stage_tactical", n_runs=50, seed=42, workers=1)
    with patch.object(fleet_validate, "run_mc_campaign",
                       return_value=_fake_report(cep_90=250.0)):
        r = evaluate_rocket("single_stage_tactical", cfg, FleetGate(cep_max_m=100.0))
    assert r.passed is False
    assert any("CEP-90" in reason for reason in r.failure_reasons)


def test_evaluate_rocket_fails_on_success_rate():
    cfg = MCConfig(preset="test", n_runs=50, seed=42, workers=1)
    with patch.object(fleet_validate, "run_mc_campaign",
                       return_value=_fake_report(cep_90=30.0, success_rate=0.80)):
        r = evaluate_rocket("test", cfg, FleetGate(success_rate_min=0.95))
    assert r.passed is False
    assert any("success_rate" in reason for reason in r.failure_reasons)


def test_evaluate_rocket_fails_on_max_q_and_max_g():
    cfg = MCConfig(preset="test", n_runs=50, seed=42, workers=1)
    with patch.object(fleet_validate, "run_mc_campaign",
                       return_value=_fake_report(
                           cep_90=30.0, max_q_p99=2e6, max_g_p99=80.0)):
        r = evaluate_rocket("test", cfg, FleetGate())
    assert r.passed is False
    assert any("max-Q" in reason for reason in r.failure_reasons)
    assert any("max-G" in reason for reason in r.failure_reasons)


# ---------------------------------------------------------------------------
# run_fleet_validation — aggregate
# ---------------------------------------------------------------------------

def test_fleet_verdict_aggregates_results():
    with patch.object(fleet_validate, "run_mc_campaign") as mock_run:
        mock_run.side_effect = [
            _fake_report(cep_90=50.0),
            _fake_report(cep_90=500.0),        # fails
            _fake_report(cep_90=90.0),
        ]
        report = run_fleet_validation(
            presets=["a", "b", "c"],
            n_runs=50, seed=42, workers=1,
        )
    assert report.total_presets == 3
    assert report.n_pass == 2
    assert report.n_fail == 1
    assert [r.preset for r in report.rockets] == ["a", "b", "c"]
    assert report.rockets[1].passed is False


def test_fleet_catches_exceptions_per_rocket():
    def side_effect(cfg):
        if cfg.preset == "explodes":
            raise RuntimeError("kaboom")
        return _fake_report(cep_90=50.0)

    with patch.object(fleet_validate, "run_mc_campaign", side_effect=side_effect):
        report = run_fleet_validation(
            presets=["ok", "explodes", "also_ok"],
            n_runs=10, seed=42, workers=1,
        )
    assert report.n_pass == 2
    assert report.n_fail == 1
    exploded = next(r for r in report.rockets if r.preset == "explodes")
    assert exploded.passed is False
    assert any("kaboom" in reason for reason in exploded.failure_reasons)


# ---------------------------------------------------------------------------
# CLI smoke (exit codes)
# ---------------------------------------------------------------------------

def test_cli_returns_nonzero_when_no_presets():
    with patch.object(fleet_validate, "discover_presets", return_value=[]):
        rc = fleet_validate.main(["--runs", "1"])
    assert rc == 2


def test_cli_returns_zero_on_all_pass():
    with patch.object(fleet_validate, "discover_presets",
                       return_value=["a", "b"]), \
         patch.object(fleet_validate, "run_mc_campaign",
                       return_value=_fake_report(cep_90=50.0)):
        rc = fleet_validate.main(["--runs", "1", "--workers", "1"])
    assert rc == 0


def test_cli_returns_one_on_any_fail():
    def side_effect(cfg):
        return _fake_report(cep_90=999.0 if cfg.preset == "bad" else 50.0)

    with patch.object(fleet_validate, "discover_presets",
                       return_value=["ok", "bad"]), \
         patch.object(fleet_validate, "run_mc_campaign", side_effect=side_effect):
        rc = fleet_validate.main(["--runs", "1", "--workers", "1"])
    assert rc == 1


# ---------------------------------------------------------------------------
# JSON output round-trip
# ---------------------------------------------------------------------------

def test_cli_writes_json_report(tmp_path):
    out = tmp_path / "fleet.json"
    with patch.object(fleet_validate, "discover_presets",
                       return_value=["a"]), \
         patch.object(fleet_validate, "run_mc_campaign",
                       return_value=_fake_report(cep_90=50.0)):
        rc = fleet_validate.main(
            ["--runs", "1", "--workers", "1", "--json", str(out)],
        )
    assert rc == 0
    assert out.exists()
    import json
    data = json.loads(out.read_text())
    assert data["total_presets"] == 1
    assert data["n_pass"] == 1
    assert data["rockets"][0]["preset"] == "a"


# ---------------------------------------------------------------------------
# End-to-end against the synthetic backend (no patching)
# ---------------------------------------------------------------------------

def test_end_to_end_with_synthetic_mc():
    """Run the real fleet validator using the MC synthetic fallback.

    This guarantees the whole pipeline works even without the C++
    simulator. 20 runs × all presets completes in < 2 seconds.
    """
    presets = discover_presets()
    if not presets:
        pytest.skip("no presets available")
    report = run_fleet_validation(
        presets=presets,
        n_runs=20,
        seed=42,
        workers=1,        # sequential — avoid multi-process pickle quirks
        duration=10.0,
        gate=FleetGate(
            cep_max_m=1e9,
            success_rate_min=0.0,
            max_q_max_pa=1e12,
            max_g_max=1e9,
        ),
    )
    assert report.total_presets == len(presets)
    assert report.n_pass == len(presets)     # permissive gate → all pass
    for r in report.rockets:
        assert r.n_runs == 20
        assert r.success_rate >= 0.0
