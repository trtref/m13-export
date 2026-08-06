"""Tests for ``tools/dare_offline_runner.py`` — R7.3.1.

Three layers of coverage:

  1. Parity — the offline runner produces the SAME K matrix as
     ``solve_dare`` called directly on the equivalent (A, B, Q, R).
     This is the contract that lets J-R7.3.3 swap DARE-in-constructor
     for load-from-table without changing the controller's behaviour
     at any anchor.
  2. Schema — every JSON document carries the documented fields, the
     anchors line up with the requested grid, and the matrices have
     the right shapes.
  3. Determinism — two consecutive runs produce byte-identical bodies
     (modulo the volatile ``generated_utc`` timestamp). This is the
     ``--check`` mode guarantee that the CI drift gate relies on.

@req SR-CTL-GAIN-TABLE-001 — R7.3.1
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))
sys.path.insert(0, str(ROOT))

from m13_py import math as jm  # noqa: E402

# Import the runner as a module so we can call its helpers directly.
import tools.dare_offline_runner as runner  # noqa: E402


# ---------------------------------------------------------------------------
# 1. Parity — offline output == in-process solve_dare result
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "mach,alt",
    [
        (1.0, 0.0),       # baseline anchor — matches make_default exactly
        (0.5, 0.0),
        (2.0, 10000.0),
        (4.0, 20000.0),
    ],
)
def test_offline_matches_in_process_solve_dare(mach: float, alt: float) -> None:
    """The runner-built K must equal ``solve_dare`` called directly
    on the same (A, B, Q, R)."""
    A, B, Q, R, _scale = runner._build_plant(mach, alt)

    opts = jm.DareOptions()
    opts.max_iterations = 5000
    opts.tolerance = 1.0e-10

    direct = jm.solve_dare(A, B, Q, R, opts)
    via_runner = runner._solve_anchor(mach, alt, opts)

    # Round-tripped through Python lists → np arrays — must still be
    # bit-exact since float repr is round-trip safe.
    K_runner = np.asarray(via_runner.K_matrix, dtype=np.float64)
    P_runner = np.asarray(via_runner.P_matrix, dtype=np.float64)

    np.testing.assert_array_equal(K_runner, np.asarray(direct.K))
    np.testing.assert_array_equal(P_runner, np.asarray(direct.P))
    assert via_runner.solver_iterations == direct.iterations
    assert via_runner.residual_norm == pytest.approx(direct.residual_norm)
    assert via_runner.converged is True


def test_baseline_anchor_matches_lqr_make_default_K() -> None:
    """The (mach=1, alt=0) anchor MUST produce the same K matrix that
    ``LqrControllerParams::make_default`` does in C++ — this is what
    makes the in-process → load-from-table swap (R7.3.3) safe.

    The reference value comes from the same DARE call wired by
    ``LqrController::recompute_gain``; if anyone touches the cost
    weights without updating both sides, this test will scream.
    """
    A, B, Q, R, scale = runner._build_plant(1.0, 0.0)
    assert scale == pytest.approx(1.0), (
        "baseline anchor must apply zero scaling so it equals "
        "LqrControllerParams::make_default exactly"
    )
    opts = jm.DareOptions()
    opts.max_iterations = 5000
    opts.tolerance = 1.0e-10
    direct = jm.solve_dare(A, B, Q, R, opts)

    # Sanity: the cost weights match the C++ default (Q penalises
    # attitude 2× more than rate; R = 0.1 * I).
    np.testing.assert_array_equal(Q[:3, :3], 2.0 * np.eye(3))
    np.testing.assert_array_equal(Q[3:, 3:], np.eye(3))
    np.testing.assert_array_equal(R, 0.1 * np.eye(3))

    # The leading entry of K is the gold value used in test_solve_dare
    # — locks in the regression baseline.
    assert direct.K.shape == (3, 6)
    assert direct.K[0, 0] == pytest.approx(4.375864625568378, rel=1e-12)


# ---------------------------------------------------------------------------
# 2. Schema validation
# ---------------------------------------------------------------------------
def test_grid_sweep_produces_one_anchor_per_pair() -> None:
    mach_grid = [0.5, 1.0, 2.0]
    alt_grid = [0.0, 10000.0]
    doc = runner.build_gain_table(mach_grid, alt_grid, verbose=False)
    assert len(doc.anchors) == len(mach_grid) * len(alt_grid)
    pairs = {(a.mach, a.altitude_m) for a in doc.anchors}
    assert pairs == {
        (m, a) for m in mach_grid for a in alt_grid
    }


def test_each_anchor_carries_full_schema() -> None:
    doc = runner.build_gain_table([1.0], [0.0], verbose=False)
    assert len(doc.anchors) == 1
    a = doc.anchors[0]
    assert isinstance(a.mach, float)
    assert isinstance(a.altitude_m, float)
    assert isinstance(a.label, str) and a.label
    assert isinstance(a.control_authority_scale, float)
    K = np.asarray(a.K_matrix, dtype=np.float64)
    P = np.asarray(a.P_matrix, dtype=np.float64)
    assert K.shape == (3, 6), f"K shape: {K.shape}"
    assert P.shape == (6, 6), f"P shape: {P.shape}"
    # P must be symmetric (DARE produces PSD solutions)
    np.testing.assert_allclose(P, P.T, atol=1e-12)
    assert a.solver_iterations >= 1
    assert a.residual_norm < 1.0e-9
    assert a.converged is True


def test_document_carries_top_level_metadata() -> None:
    doc = runner.build_gain_table([1.0], [0.0], verbose=False)
    assert doc.schema_version == "1.0.0"
    assert doc.schema_id == "jihad.gnc.lqr_attitude_gain_table"
    assert doc.generator == "tools/dare_offline_runner.py"
    assert doc.state_dim == 6
    assert doc.input_dim == 3
    assert doc.dt_s == pytest.approx(0.01)
    assert doc.mach_grid == [1.0]
    assert doc.altitude_grid_m == [0.0]
    assert doc.dare_options["max_iterations"] == 5000
    assert doc.dare_options["tolerance"] == pytest.approx(1.0e-10)
    assert doc.dare_options == pytest.approx({
        "max_iterations": 5000,
        "tolerance": 1.0e-10,
        "regulariser_eps": 1.0e-12,
        "max_condition_number": 1.0e12,
        "psd_tolerance": 1.0e-10,
        "rank_tolerance": 1.0e-9,
        "unit_circle_tolerance": 1.0e-8,
        "stability_margin": 1.0e-9,
        "equation_residual_tolerance": 1.0e-8,
    })


def test_document_carries_atmosphere_provenance() -> None:
    """J-ATM-UNIFY.4.4 — the canary stamps the ``isa_standard`` profile its
    density-ratio scale reads + that profile's committed SHA-256 seal (Rule
    #36/#67/#68), so the gain_table.json is not silently atmosphere-blind."""
    from m13_py.server import atmosphere_lookup as al

    doc = runner.build_gain_table([1.0], [0.0], verbose=False)
    assert doc.atmosphere_profile_id == al.DEFAULT_PROFILE_ID == "isa_standard"
    assert doc.atmosphere_profile_sha256 == al.profile_sha256("isa_standard")
    assert len(doc.atmosphere_profile_sha256) == 64


def test_grid_sorted_and_deduplicated() -> None:
    """Out-of-order / duplicate inputs must be sorted + deduped."""
    doc = runner.build_gain_table(
        mach_grid=[2.0, 0.5, 1.0, 0.5],
        altitude_grid_m=[10000.0, 0.0, 0.0],
        verbose=False,
    )
    assert doc.mach_grid == [0.5, 1.0, 2.0]
    assert doc.altitude_grid_m == [0.0, 10000.0]


def test_empty_grid_raises() -> None:
    with pytest.raises(ValueError):
        runner.build_gain_table([], [0.0], verbose=False)
    with pytest.raises(ValueError):
        runner.build_gain_table([1.0], [], verbose=False)


# ---------------------------------------------------------------------------
# 3. Determinism — needed for the --check CI gate.
# ---------------------------------------------------------------------------
def test_two_consecutive_runs_byte_identical(tmp_path: Path) -> None:
    """The body of the document must be deterministic — the volatile
    ``generated_utc`` is the only field allowed to change between
    runs. Anything else moving would defeat the --check drift gate.
    """
    out1 = tmp_path / "first.json"
    out2 = tmp_path / "second.json"

    rc1 = runner.main([
        "--output", str(out1),
        "--mach", "0.5,1.0,2.0",
        "--altitude", "0,10000",
        "--quiet",
    ])
    assert rc1 == 0
    rc2 = runner.main([
        "--output", str(out2),
        "--mach", "0.5,1.0,2.0",
        "--altitude", "0,10000",
        "--quiet",
    ])
    assert rc2 == 0

    body1 = runner._strip_volatile(out1.read_text(encoding="utf-8"))
    body2 = runner._strip_volatile(out2.read_text(encoding="utf-8"))
    assert body1 == body2, "non-deterministic content in gain table"


# ---------------------------------------------------------------------------
# 4. CLI integration — full subprocess round-trip on the reference file.
# ---------------------------------------------------------------------------
REFERENCE_TABLE = ROOT / "data" / "gain_tables" / "lqr_attitude_default.json"


@pytest.mark.skipif(
    not REFERENCE_TABLE.is_file(),
    reason=(
        "reference table not yet checked in (first generation happens "
        "at R7.3.1 closure)"
    ),
)
def test_reference_table_check_mode_passes() -> None:
    """The checked-in reference must round-trip — if anyone edits
    the runner or its baseline without updating the file, this test
    flags it BEFORE the CI gate does in the cpp-embedded job.
    """
    rc = subprocess.call(
        [
            sys.executable,
            str(ROOT / "tools" / "dare_offline_runner.py"),
            "--output", str(REFERENCE_TABLE),
            "--check",
            "--quiet",
        ],
        env={**os.environ, "PYTHONPATH": str(ROOT / "py_glue")},
    )
    assert rc == 0, "reference gain table drift — re-run without --check"


@pytest.mark.skipif(
    not REFERENCE_TABLE.is_file(),
    reason="reference table not yet checked in",
)
def test_reference_table_carries_50_anchors() -> None:
    payload = json.loads(REFERENCE_TABLE.read_text(encoding="utf-8"))
    assert len(payload["anchors"]) == 50, (
        f"reference table must hold 50 anchors (10 Mach × 5 altitude); "
        f"got {len(payload['anchors'])}"
    )
    # First anchor is (mach=0.5, alt=0), last is (mach=4.0, alt=20000) —
    # outer Mach × inner altitude.
    first = payload["anchors"][0]
    assert first["mach"] == pytest.approx(0.5)
    assert first["altitude_m"] == pytest.approx(0.0)
    last = payload["anchors"][-1]
    assert last["mach"] == pytest.approx(4.0)
    assert last["altitude_m"] == pytest.approx(20000.0)
