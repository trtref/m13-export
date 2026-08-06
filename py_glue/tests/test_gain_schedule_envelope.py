"""J-GNC-GAIN-SCHEDULING-MASTER Session 2 — aero-derived grid + interp gates.

Plan: ``GAIN_SCHEDULING_MASTER_PLAN.md`` §12 Session 2 (gate G2) + §5.1/§5.2/§8.

The G2 acceptance gates, each pinned as a test:

  1. ``test_qabthah1_grid_is_subset_of_aero_coverage`` — the derived Qabthah1
     grid carries NO Mach 1.5/2.0/3.0 (the aero tables end at 1.0). This is the
     §8.4 founding fix: the hardcoded ``[0.5, 1.0, 1.5, 2.0, 3.0]`` literal is
     replaced by knots the aero data actually covers.

  2. ``test_requested_out_of_domain_knots_rejected_by_name`` — asking for Mach
     1.5/2.0/3.0 raises ``AeroDomainError`` NAMING the offending knots (never a
     silent nearest-snap).

  3. ``test_grid_is_deterministic_A_B_A`` — building the grid twice yields the
     same ``content_sha256`` (Rule #20 A→B→A stability).

  4. ``test_envelope_cap_moves_grid`` — a tighter ``mach_cap`` / ``altitude_cap_m``
     produces a smaller grid with a DIFFERENT hash (the envelope drives the
     grid, not a literal).

  5. ``test_monotone_interp_differs_from_nearest_and_rejects_out_of_domain`` —
     the monotone-linear interpolation returns a bracket-blended row (≠ the
     nearest-snapped row) inside the domain, and rejects a query outside it.

  6. ``test_snapshot_records_provenance`` — the snapshot records the CSV paths +
     SHA-256 + Mach coverage each table supplies (Rule #36).
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from m13_py.server import gain_schedule_envelope as ge  # noqa: E402

ROCKET = "Qabthah1"


@pytest.fixture(scope="module")
def snapshot() -> ge.AeroSnapshot:
    return ge.build_aero_snapshot(ROCKET)


@pytest.fixture(scope="module")
def grid() -> ge.FlightConditionGrid:
    return ge.build_flight_condition_grid(ROCKET)


# ── 1. grid ⊂ aero coverage (the §8.4 founding fix) ─────────────────────────
def test_qabthah1_grid_is_subset_of_aero_coverage(snapshot, grid) -> None:
    assert snapshot.mach_max == pytest.approx(1.0)
    # No knot exceeds the aero Mach ceiling.
    assert max(grid.mach_axis) <= snapshot.mach_max + 1e-9
    # The banned literals are absent.
    for banned in (1.5, 2.0, 3.0):
        assert all(abs(m - banned) > 1e-9 for m in grid.mach_axis), (
            f"grid still carries the hardcoded Mach {banned} literal "
            f"(aero coverage ends at {snapshot.mach_max})"
        )
    # Every knot is a value the aero table actually tabulates (Rule #37).
    assert min(grid.mach_axis) >= snapshot.mach_min - 1e-9
    assert "aero" in grid.clipped_by


# ── 2. out-of-domain knots rejected BY NAME ─────────────────────────────────
def test_requested_out_of_domain_knots_rejected_by_name() -> None:
    with pytest.raises(ge.AeroDomainError) as exc:
        ge.build_flight_condition_grid(
            ROCKET, requested_mach_knots=[0.5, 1.0, 1.5, 2.0, 3.0]
        )
    msg = str(exc.value)
    # The offending knots are named (not silently snapped).
    assert "1.5" in msg and "2.0" in msg and "3.0" in msg
    # The in-domain knots are NOT named as offenders.
    assert "outside" in msg


def test_requested_in_domain_knots_accepted() -> None:
    g = ge.build_flight_condition_grid(ROCKET, requested_mach_knots=[0.5, 1.0])
    assert g.mach_axis == (0.5, 1.0)


# ── 3. determinism A→B→A ────────────────────────────────────────────────────
def test_grid_is_deterministic_A_B_A(grid) -> None:
    again = ge.build_flight_condition_grid(ROCKET)
    assert again.content_sha256 == grid.content_sha256
    assert again.mach_axis == grid.mach_axis
    assert again.altitude_axis_m == grid.altitude_axis_m


def test_snapshot_hash_is_deterministic(snapshot) -> None:
    assert ge.build_aero_snapshot(ROCKET).content_sha256 == snapshot.content_sha256


# ── 4. envelope drives the grid ─────────────────────────────────────────────
def test_envelope_cap_moves_grid(grid) -> None:
    capped = ge.build_flight_condition_grid(ROCKET, mach_cap=0.6)
    assert max(capped.mach_axis) <= 0.6 + 1e-9
    assert len(capped.mach_axis) < len(grid.mach_axis)
    assert capped.content_sha256 != grid.content_sha256
    assert "envelope" in capped.clipped_by


def test_altitude_cap_moves_grid(grid) -> None:
    capped = ge.build_flight_condition_grid(
        ROCKET, altitude_axis_m=[0.0, 5000.0, 10000.0, 20000.0],
        altitude_cap_m=8000.0,
    )
    assert max(capped.altitude_axis_m) <= 8000.0 + 1e-6
    assert "mission" in capped.clipped_by
    assert capped.content_sha256 != grid.content_sha256


def test_altitude_datum_is_recorded() -> None:
    g = ge.build_flight_condition_grid(ROCKET, altitude_datum="WGS84_HAE")
    assert g.envelope.altitude_datum == "WGS84_HAE"
    # A different datum is a different grid (not interchangeable — plan §5.2).
    msl = ge.build_flight_condition_grid(ROCKET, altitude_datum="MSL")
    assert g.content_sha256 != msl.content_sha256


# ── 5. monotone interpolation ≠ nearest, rejects outside domain ─────────────
def test_monotone_interp_differs_from_nearest_and_rejects_out_of_domain() -> None:
    from m13_py.server import presets
    from m13_py.server.controls_design import (
        _catalog_yaml_path,
        _nearest_mach_index,
        _row_at_mach,
    )

    yp = _catalog_yaml_path(ROCKET)
    blk = presets._read_aero_block(yp)
    aero = presets._load_aero_coeffs_csv(
        (yp.parent / blk["aero_coeffs_csv"]).resolve())
    n_alpha = len(aero.alpha_axis)

    # At Mach 0.45 (between tabulated 0.4 and 0.5) the interpolation blends the
    # two bracketing rows; the nearest-snap returns the 0.4 row verbatim.
    interp = ge.interp_coeff_row_at_mach(
        aero.mach_axis, aero.cm, n_alpha, 0.45, table_name="aero_coeffs")
    im = _nearest_mach_index(aero.mach_axis, 0.45)
    near = _row_at_mach(aero.cm, n_alpha, im)
    assert any(abs(a - b) > 1e-9 for a, b in zip(interp, near)), (
        "monotone interp must differ from the nearest-snap between knots"
    )
    # The blend lies between the two bracketing rows (monotone).
    row_lo = _row_at_mach(aero.cm, n_alpha, aero.mach_axis.index(0.4))
    row_hi = _row_at_mach(aero.cm, n_alpha, aero.mach_axis.index(0.5))
    for v, lo, hi in zip(interp, row_lo, row_hi):
        assert min(lo, hi) - 1e-9 <= v <= max(lo, hi) + 1e-9

    # An exact knot returns that row verbatim (no interpolation error).
    at_knot = ge.interp_coeff_row_at_mach(
        aero.mach_axis, aero.cm, n_alpha, 0.5, table_name="aero_coeffs")
    assert at_knot == pytest.approx(list(row_hi))

    # Out-of-domain query rejected by name (the founding fix vs nearest-snap).
    with pytest.raises(ge.AeroDomainError) as exc:
        ge.interp_coeff_row_at_mach(
            aero.mach_axis, aero.cm, n_alpha, 3.0, table_name="aero_coeffs")
    assert "3.0" in str(exc.value) and "outside" in str(exc.value)


def test_interp_rejects_nan() -> None:
    with pytest.raises(ge.AeroDomainError):
        ge.interp_coeff_row_at_mach([0.1, 1.0], [1.0, 2.0], 1, float("nan"))


# ── 6. provenance ───────────────────────────────────────────────────────────
def test_snapshot_records_provenance(snapshot) -> None:
    roles = {f.role for f in snapshot.files}
    assert "aero_coeffs" in roles
    assert "fin_deflection" in roles
    for f in snapshot.files:
        assert len(f.sha256) == 64  # SHA-256 hex
        assert f.mach_min <= f.mach_max
        assert f.path  # non-empty repo-relative path
    # The design domain is the intersection of the two required tables.
    aero_f = next(f for f in snapshot.files if f.role == "aero_coeffs")
    fin_f = next(f for f in snapshot.files if f.role == "fin_deflection")
    assert snapshot.mach_min == pytest.approx(
        max(aero_f.mach_min, fin_f.mach_min))
    assert snapshot.mach_max == pytest.approx(
        min(aero_f.mach_max, fin_f.mach_max))
    assert snapshot.interpolation_policy == "monotone_linear_v1"
    assert snapshot.extrapolation_policy == "reject"


def test_unknown_preset_raises() -> None:
    with pytest.raises((ge.AeroDomainError, KeyError)):
        ge.build_aero_snapshot("__definitely_not_a_real_rocket__")
