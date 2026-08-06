"""J-R10.6.2 — Airbreathing propulsion steady-state validation gate.

Anchors ``tools/validate_propulsion_fleet.py`` as a CI guard against
regressions in the R10.1 ``RamjetEngine`` and R10.2 ``ScramjetEngine`` C++
models.  Every airbreathing rocket in the fleet (``meteor_lite``,
``asmp_lite``, ``x43_lite``) is required to:

  * run a steady-state burn at its design Mach + altitude without raising,
  * produce an *operational* terminal verdict (``Nominal`` / ``Lean`` /
    ``Rich`` / ``OutOfFuel`` / ``HighEnthalpyDerated`` for scramjet) — never
    ``Unstart``, ``Flameout``, or ``BelowLightingMach`` at the design point,
  * land all three steady-state metrics (``avg_thrust_N``, ``avg_isp_fuel_s``,
    ``burn_time_s``) inside the open-literature bands declared in the
    validation tool.

The bands themselves live next to the tool (single source of truth — see
``tools/validate_propulsion_fleet.py``); this file *consumes* them so that
the test suite cannot drift from the CLI report.

@req SR-PROP-VAL-001 — DAL B airbreathing propulsion validation gate
@req SR-DSN-RAMJET-001
@req SR-DSN-SCRAMJET-001
@req SR-FLEET-AIRBREATHING-001
"""
from __future__ import annotations

import json
import math
import subprocess
import sys
from pathlib import Path
from typing import List

import pytest

# The tool lives at the repository root under ``tools/``; add it to sys.path
# so we can import its public entry points without packaging it as a module.
_REPO_ROOT = Path(__file__).resolve().parents[2]
_TOOLS_DIR = _REPO_ROOT / "tools"
sys.path.insert(0, str(_TOOLS_DIR))

import validate_propulsion_fleet as vpf  # type: ignore  # noqa: E402


# ---------------------------------------------------------------------------
# One-shot run — every test reads from ``_RESULTS`` so the C++ engines are
# only invoked once per pytest session, not once per test (5+ tests × 3 cases
# × ~1 s each would otherwise add up).
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def results() -> List[vpf._CaseResult]:
    out = vpf.run_validation()
    assert len(out) == 3, f"expected 3 airbreathing cases, got {len(out)}"
    return out


@pytest.fixture(scope="module")
def cases():
    return vpf.list_cases()


# ---------------------------------------------------------------------------
# Per-case parametrised tests — these give pytest's report a clean per-rocket
# row instead of one all-or-nothing assertion.
# ---------------------------------------------------------------------------

_ROCKET_IDS = ("meteor_lite", "asmp_lite", "x43_lite")


@pytest.mark.parametrize("rocket_id", _ROCKET_IDS)
def test_engine_sim_runs_without_raising(results, rocket_id: str) -> None:
    """The C++ engine sim completes for every airbreathing rocket."""
    r = next(x for x in results if x.rocket_id == rocket_id)
    assert r.error is None, (
        f"{rocket_id}: simulate_*_burn raised: {r.error}"
    )


@pytest.mark.parametrize("rocket_id", _ROCKET_IDS)
def test_terminal_verdict_is_operational(results, rocket_id: str) -> None:
    """No Unstart / Flameout / BelowLightingMach at the published design point.

    A non-operational verdict at the design Mach + altitude indicates the
    physics model has regressed — the rocket cannot light its motor at the
    very condition it was specified for.
    """
    r = next(x for x in results if x.rocket_id == rocket_id)
    assert r.verdict_operational, (
        f"{rocket_id}: terminal verdict {r.final_verdict!r} is non-operational "
        f"at design point (Mach {r.design_mach}, "
        f"alt {r.design_altitude_m / 1000.0:.1f} km, throttle {r.throttle})"
    )


@pytest.mark.parametrize("rocket_id", _ROCKET_IDS)
def test_metrics_are_finite_and_nonnegative(results, rocket_id: str) -> None:
    """No NaN / Inf / negative values from the engine sim."""
    r = next(x for x in results if x.rocket_id == rocket_id)
    for name, value in (
        ("avg_thrust_N", r.avg_thrust_N),
        ("avg_isp_fuel_s", r.avg_isp_fuel_s),
        ("burn_time_s", r.burn_time_s),
        ("total_impulse_Ns", r.total_impulse_Ns),
        ("fuel_consumed_kg", r.fuel_consumed_kg),
    ):
        assert math.isfinite(value), f"{rocket_id}.{name} is non-finite: {value}"
        assert value >= 0.0, f"{rocket_id}.{name} is negative: {value}"


@pytest.mark.parametrize("rocket_id", _ROCKET_IDS)
def test_steady_state_metrics_inside_open_literature_bands(
    results, rocket_id: str
) -> None:
    """avg_thrust, fuel-Isp, and burn_time fall inside published-literature bands."""
    r = next(x for x in results if x.rocket_id == rocket_id)
    failures = [c for c in r.band_checks if not c.inside]
    assert not failures, (
        f"{rocket_id}: {len(failures)} band(s) violated:\n"
        + "\n".join(
            f"  - {c.name} = {c.value:.2f} not in [{c.band_lo}, {c.band_hi}]"
            for c in failures
        )
        + f"\n  reference: {r.reference_source}"
    )


@pytest.mark.parametrize("rocket_id", _ROCKET_IDS)
def test_case_passed_overall(results, rocket_id: str) -> None:
    """Aggregate gate: case must pass every check (verdict + bands + structural)."""
    r = next(x for x in results if x.rocket_id == rocket_id)
    assert r.passed, (
        f"{rocket_id}: aggregate validation failed (passed={r.passed}, "
        f"verdict_op={r.verdict_operational}, "
        f"bands_ok={[c.inside for c in r.band_checks]})"
    )


# ---------------------------------------------------------------------------
# Suite-level invariants
# ---------------------------------------------------------------------------

def test_every_rocket_id_has_a_case(cases) -> None:
    """The R10.6.1 fleet migration declared 3 airbreathing rockets — they
    must all show up in the validation tool's case list (no silent gaps)."""
    seen = sorted(c.rocket_id for c in cases)
    assert seen == sorted(_ROCKET_IDS), (
        f"expected validation cases for {_ROCKET_IDS}, got {seen}"
    )


def test_each_case_has_a_reference_source(cases) -> None:
    """Every band must be backed by a published citation — no anonymous bands."""
    for c in cases:
        assert c.reference_source.strip(), (
            f"{c.rocket_id}: empty reference_source — every band needs an "
            "open-literature citation per AGENTS.md Rule #4 §Coverage Declaration"
        )


def test_every_band_is_well_formed(cases) -> None:
    """Lower bound strictly less than upper bound for every published band."""
    for c in cases:
        for band_name, band in (
            ("avg_thrust_band_N", c.avg_thrust_band_N),
            ("isp_fuel_band_s", c.isp_fuel_band_s),
            ("burn_time_band_s", c.burn_time_band_s),
        ):
            assert band.lo < band.hi, (
                f"{c.rocket_id}.{band_name}: invalid band [{band.lo}, {band.hi}]"
            )
            assert band.lo >= 0.0, (
                f"{c.rocket_id}.{band_name}: negative lower bound {band.lo}"
            )


def test_run_validation_rejects_unknown_rocket() -> None:
    """``run_validation('not_real')`` raises ``ValueError`` with the known list."""
    with pytest.raises(ValueError, match="unknown rocket_id"):
        vpf.run_validation(rocket_id="not_real_lite")


# ---------------------------------------------------------------------------
# CLI smoke — exercises the same code path CI / operators will use.
# ---------------------------------------------------------------------------

def test_cli_strict_mode_exits_zero_when_all_pass(tmp_path) -> None:
    """``validate_propulsion_fleet.py --strict --json`` exits 0 + emits valid JSON.

    This pins the contract that the gate is GREEN at the moment of session
    closure — the same invocation a CI step would run.
    """
    proc = subprocess.run(
        [sys.executable, str(_TOOLS_DIR / "validate_propulsion_fleet.py"), "--strict", "--json"],
        capture_output=True,
        text=True,
        env={"PYTHONPATH": str(_REPO_ROOT / "py_glue"), "PATH": ""},
        timeout=120,
        check=False,
    )
    assert proc.returncode == 0, (
        f"CLI returned {proc.returncode}\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    )
    payload = json.loads(proc.stdout)
    assert payload["schema"] == "jihad.propulsion_validation"
    assert payload["session"] == "J-R10.6.2"
    assert payload["summary"]["total"] == 3
    assert payload["summary"]["passed"] == 3
    # Every result must declare a verdict + citation in the JSON output.
    for r in payload["results"]:
        assert r["error"] is None
        assert r["passed"] is True
        assert r["reference_source"].strip()
        assert r["final_verdict"] in (
            "Nominal", "Lean", "Rich", "OutOfFuel", "HighEnthalpyDerated"
        )


def test_cli_single_rocket_subset(tmp_path) -> None:
    """``--rocket meteor_lite`` emits exactly one result."""
    proc = subprocess.run(
        [
            sys.executable,
            str(_TOOLS_DIR / "validate_propulsion_fleet.py"),
            "--rocket",
            "meteor_lite",
            "--json",
        ],
        capture_output=True,
        text=True,
        env={"PYTHONPATH": str(_REPO_ROOT / "py_glue"), "PATH": ""},
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0
    payload = json.loads(proc.stdout)
    assert len(payload["results"]) == 1
    assert payload["results"][0]["rocket_id"] == "meteor_lite"


def test_cli_unknown_rocket_exits_two() -> None:
    """Invocation error is exit code 2 (distinct from band failure = 1)."""
    proc = subprocess.run(
        [
            sys.executable,
            str(_TOOLS_DIR / "validate_propulsion_fleet.py"),
            "--rocket",
            "no_such_rocket",
        ],
        capture_output=True,
        text=True,
        env={"PYTHONPATH": str(_REPO_ROOT / "py_glue"), "PATH": ""},
        timeout=30,
        check=False,
    )
    # argparse rejects an out-of-choices argument with exit code 2 itself.
    assert proc.returncode == 2
