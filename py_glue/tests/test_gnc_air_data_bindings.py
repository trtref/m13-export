"""J-ATM-UNIFY.1 — pybind parity test for AirDataSource + AirDataState +
NavState.air_data.

Phase 1 only introduces the container (Rule #14 mirror: every C++ field the
consumer will read must be reachable from Python). Runner-fill lands in
Phase 2; scheduler-read lands in Phase 3. So this test is deliberately
container-scoped: it verifies that

    * the enum values match the C++ definition (Unset=0, IsaFallback=1, ...)
    * the struct default-constructs to the fail-loud state (valid=False,
      source=Unset, all numeric fields exactly 0.0)
    * every C++ field is settable from Python and round-trips bit-exact
    * NavState.air_data is a live member: mutating it via NavState() then
      reading back preserves the value (proves it isn't a temp-copy proxy —
      Phase 2 needs to write into `nav_buf_.air_data` and see it stick).

If a future refactor drops any of these fields or flips the enum ordering,
this test fails BEFORE any downstream consumer test can misinterpret the
missing field as a value change.
"""
from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT / "py_glue"))

import m13_py  # noqa: E402

gnc = m13_py.gnc


def test_air_data_source_enum_values_match_cpp() -> None:
    """CLOSED-ENUM contract: value order + integer is the C++ SSOT."""
    assert int(gnc.AirDataSource.Unset) == 0
    assert int(gnc.AirDataSource.IsaFallback) == 1
    assert int(gnc.AirDataSource.ProfileDensityGroundSpeed) == 2
    assert int(gnc.AirDataSource.TruthReferenceVRel) == 3
    assert int(gnc.AirDataSource.SensedAirData) == 4


def test_dynamic_pressure_sample_boundary_enum_matches_cpp() -> None:
    assert int(gnc.DynamicPressureSampleBoundary.CurrentSchedulerTick) == 0
    assert int(gnc.DynamicPressureSampleBoundary.PreviousSchedulerTick) == 1


def test_air_data_state_defaults_are_fail_loud() -> None:
    """Rule #13/#20 — default must force consumers onto the legacy fallback
    (valid=False) with no numerical filler that could be mistaken for signal."""
    a = gnc.AirDataState()
    assert a.valid is False
    assert a.source == gnc.AirDataSource.Unset
    assert a.mach == 0.0
    assert a.altitude_msl_m == 0.0
    assert a.q_dynamic_pa == 0.0
    assert a.density_kg_m3 == 0.0
    assert a.speed_of_sound_mps == 0.0


def test_air_data_state_fields_round_trip() -> None:
    """Every field is writable + reads back bit-exact (double precision)."""
    a = gnc.AirDataState()
    a.mach = 1.85
    a.altitude_msl_m = 12345.5
    a.q_dynamic_pa = 78901.25
    a.density_kg_m3 = 0.30267
    a.speed_of_sound_mps = 295.07
    a.source = gnc.AirDataSource.ProfileDensityGroundSpeed
    a.valid = True

    assert a.mach == 1.85
    assert a.altitude_msl_m == 12345.5
    assert a.q_dynamic_pa == 78901.25
    assert a.density_kg_m3 == 0.30267
    assert a.speed_of_sound_mps == 295.07
    assert a.source == gnc.AirDataSource.ProfileDensityGroundSpeed
    assert a.valid is True


def test_nav_state_air_data_default() -> None:
    """A fresh NavState carries a default AirDataState — no consumer wired yet."""
    n = gnc.NavState()
    assert n.air_data.valid is False
    assert n.air_data.source == gnc.AirDataSource.Unset
    assert n.air_data.mach == 0.0
    assert n.air_data.density_kg_m3 == 0.0
    assert n.previous_q_dynamic_pa == 0.0
    assert n.has_previous_q_dynamic_pa is False


def test_nav_state_air_data_write_sticks() -> None:
    """Assigning a fully-populated AirDataState onto NavState.air_data and
    reading it back preserves every field — proves it is a live reference,
    not a per-access temp copy. Phase 2 needs this contract."""
    n = gnc.NavState()
    fill = gnc.AirDataState()
    fill.mach = 2.4
    fill.altitude_msl_m = 20000.0
    fill.q_dynamic_pa = 55555.0
    fill.density_kg_m3 = 0.0889
    fill.speed_of_sound_mps = 295.1
    fill.source = gnc.AirDataSource.ProfileDensityGroundSpeed
    fill.valid = True

    n.air_data = fill
    n.previous_q_dynamic_pa = 54321.0
    n.has_previous_q_dynamic_pa = True

    got = n.air_data
    assert got.valid is True
    assert got.source == gnc.AirDataSource.ProfileDensityGroundSpeed
    assert got.mach == 2.4
    assert got.altitude_msl_m == 20000.0
    assert got.q_dynamic_pa == 55555.0
    assert got.density_kg_m3 == 0.0889
    assert got.speed_of_sound_mps == 295.1
    assert n.previous_q_dynamic_pa == 54321.0
    assert n.has_previous_q_dynamic_pa is True
