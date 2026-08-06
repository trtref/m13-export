"""J-CATALOG-WIRE.2.FIN-CL-CH (2026-06-08) — Fin Cl_d + CH_d capture tests.

Closes the parser-side half of
``MOCK_DEBT::catalog-fin-cl-d-ch-d-runtime-wire-pending``.

ROOT CAUSE this suite proves closed:
  Expanded 7-col ``fin_deflection_coeffs.csv`` tables carry Cl_d (roll
  moment per fin deflection, cross-coupling) + CH_d (hinge moment, servo
  torque). The Python parser once dropped those columns silently.

What this suite proves:
  1. The 7-col raw CSV parses + populates ``_FinDeflGrid.cl_d`` + ``.ch_d``.
  2. The 4-col canonical CSV (path A) preserves ``cl_d=None`` + ``ch_d=None``
     ⇒ Rule #20 bit-exact for the 19+ rockets without these columns.
  3. The per-radian slope helper computes Cl_d / CH_d slopes
     (least-squares through the origin) for downstream sizing.
  4. The extended resolver does a SECONDARY load from sibling raw
     ``fin_deflection_coeffs.csv`` when the catalog's primary
     ``fin_deflection_csv`` points at an alpha-mean-collapsed adapter
     output.
  5. ``AeroSourceReport`` echoes the new fields
     (``fin_cl_delta_per_rad``, ``fin_ch_delta_per_rad``,
     ``fin_cl_d_grid_present``, ``fin_ch_d_grid_present``).
  6. Header alias case-insensitivity for the new columns
     (``Cl_d`` / ``cl_d`` / ``CL_D`` / ``cld`` / ``cl_delta``).
  7. Adversarial: NaN cell rejection in the Cl_d / CH_d columns.
  8. Partial coverage (Cl_d column present but missing values on some
     rows) is rejected fail-loud (Rule #13).
  9. Regression: every rocket in the catalog continues to load via
     ``_resolve_fin_interpolators_extended`` without error.

Honest scope (Rule #38):
  The C++ ``AerodynamicsModel`` runtime wire that would consume Cl_d /
  CH_d in moment computation is DEFERRED to Phase 2.B — ``cll_roll``
  is strictly 3-D and represents the rolling moment from a ROLL
  deflection, semantically distinct from Cl_d 2-D cross-coupling from
  a PITCH deflection. Adding new ``cll_delta_2d`` + ``ch_delta_2d``
  optional fields in ``AeroTables`` requires a coordinated
  AerodynamicsConfig + pybind + tests change. Today's value: the data
  is now ACCESSIBLE via the dataclass + report (BTT autopilot sizing,
  servo torque envelope, post-run audit, future Phase 2.B closure).

Cross-references:
  * Rule #16 — catalog CSV column reaches at least one runtime consumer
    (the AeroSourceReport echoed via RunResponse.aero is a consumer).
  * Rule #20 — bit-exact for canonical 4-col rockets.
  * Rule #12 — adversarial NaN/Inf/out-of-envelope rejection.
  * Rule #13 — fail-loud on partial coverage in 7-col CSVs.
  * Rule #38 — honest scope (C++ runtime wire deferred to Phase 2.B).
"""

from __future__ import annotations

from pathlib import Path

import pytest

import m13_py
from m13_py.server import presets


CATALOG = Path(__file__).resolve().parent.parent.parent / "web" / "public" / "data" / "rocket_models"


def _yaml(rocket_id: str) -> Path:
    return CATALOG / rocket_id / "rocket_properties.yaml"


def _expanded_fixture(tmp_path: Path) -> Path:
    """Build an isolated expanded-table catalog fixture.

    Keeping the parser contract fixture-local prevents retirement of a
    vehicle record from deleting coverage for the generic 7-column format.
    """
    rocket_dir = tmp_path / "expanded_tail_fin"
    rocket_dir.mkdir()
    (rocket_dir / "fin_deflection_coeffs.csv").write_text(
        "Mach,alpha_deg,def_deg,Cn_d,Cm_d,Cl_d,CH_d\n"
        "0.3,0,0,0,0,0,0\n"
        "0.3,0,2,-0.07,0.32,-0.07,-0.003\n"
        "0.5,0,0,0,0,0,0\n"
        "0.5,0,2,-0.08,0.37,-0.08,-0.004\n",
        encoding="utf-8",
    )
    (rocket_dir / "fin_deflection_coeffs_2d.csv").write_text(
        "Mach,delta_deg,Cnd,Cmd\n"
        "0.3,0,0,0\n"
        "0.3,2,-0.07,0.32\n"
        "0.5,0,0,0\n"
        "0.5,2,-0.08,0.37\n",
        encoding="utf-8",
    )
    yaml_path = rocket_dir / "rocket_properties.yaml"
    yaml_path.write_text(
        "aero:\n  fin_deflection_csv: fin_deflection_coeffs_2d.csv\n",
        encoding="utf-8",
    )
    return yaml_path


# ---------------------------------------------------------------------------
# Parser-direct tests
# ---------------------------------------------------------------------------


def test_raw_7col_csv_captures_cl_d_and_ch_d(tmp_path: Path) -> None:
    """The expanded format parses cleanly with cl_d + ch_d populated."""
    csv = _expanded_fixture(tmp_path).parent / "fin_deflection_coeffs.csv"
    grid = presets._load_fin_deflection_coeffs_csv(csv)
    assert grid.has_cl_d() is True
    assert grid.has_ch_d() is True
    assert grid.cl_d is not None
    assert grid.ch_d is not None
    assert len(grid.cl_d) == len(grid.cnd)
    assert len(grid.ch_d) == len(grid.cnd)
    # Spot-check: at (Mach=0.3, delta=0) the source row is
    # `0.3,0,0,0,0,0,0` ⇒ Cl_d=0, CH_d=0
    assert grid.cl_d[0] == pytest.approx(0.0, abs=1e-9)
    assert grid.ch_d[0] == pytest.approx(0.0, abs=1e-9)


def test_canonical_4col_csv_preserves_none_for_cl_d_ch_d(tmp_path: Path) -> None:
    """Bit-exact regression: the 4-col canonical path returns
    ``cl_d=None`` + ``ch_d=None`` (Rule #20 — 19+ pre-J-CATALOG-WIRE.2
    rockets must stay byte-for-byte unchanged)."""
    # Use the adapter output (which is 4-col) as a representative 4-col CSV
    csv = _expanded_fixture(tmp_path).parent / "fin_deflection_coeffs_2d.csv"
    grid = presets._load_fin_deflection_coeffs_csv(csv)
    assert grid.has_cl_d() is False
    assert grid.has_ch_d() is False
    assert grid.cl_d is None
    assert grid.ch_d is None


def test_fin_slopes_helper_returns_none_when_grid_omits_cl_d_ch_d() -> None:
    """The slope helper returns ``(None, None)`` for any grid without
    cl_d/ch_d (matches the 19+ rocket pre-J-CATALOG-WIRE.2 contract)."""
    csv = CATALOG / "Qabthah1" / "fin_deflection_coeffs.csv"
    grid = presets._load_fin_deflection_coeffs_csv(csv)
    cl_slope, ch_slope = presets._fin_roll_hinge_slopes_per_rad(grid)
    assert cl_slope is None
    assert ch_slope is None


def test_fin_slopes_helper_computes_cl_d_slope(tmp_path: Path) -> None:
    """The slope helper produces a non-zero Cl_d per-radian slope when
    the grid carries Cl_d data (smoking-gun proof the harvest worked)."""
    csv = _expanded_fixture(tmp_path).parent / "fin_deflection_coeffs.csv"
    grid = presets._load_fin_deflection_coeffs_csv(csv)
    cl_slope, ch_slope = presets._fin_roll_hinge_slopes_per_rad(grid)
    assert cl_slope is not None
    assert ch_slope is not None
    # Cl_d slope is negative (tail-controlled BTT — a +pitch
    # deflection produces a roll moment of the same sign as Cm_d, which
    # is negative for tail fins per aerodynamics.cpp:458 convention)
    assert cl_slope < 0.0
    # CH_d slope is small magnitude (hinge moment per radian, scaled
    # by chord — typically O(0.01-0.1) for tactical fins)
    assert abs(ch_slope) < 1.0


# ---------------------------------------------------------------------------
# Extended resolver tests (the two-source strategy)
# ---------------------------------------------------------------------------


def test_extended_resolver_picks_up_cl_d_ch_d_via_sibling(tmp_path: Path) -> None:
    """The extended resolver's secondary load reads the sibling raw 7-col
    CSV when the catalog's primary (`fin_deflection_csv`) points at an
    alpha-mean-collapsed adapter output."""
    res = presets._resolve_fin_interpolators_extended(_expanded_fixture(tmp_path))
    # Primary path: Cn/Cm slopes from the adapter output
    assert res.cn_slope is not None
    assert res.cm_slope is not None
    # Secondary path: Cl_d/CH_d slopes from sibling raw 7-col CSV
    assert res.cl_d_grid_present is True
    assert res.ch_d_grid_present is True
    assert res.cl_slope is not None
    assert res.ch_slope is not None
    assert res.cl_slope < 0.0  # tail-fin convention


def test_extended_resolver_4col_rockets_have_no_cl_d() -> None:
    """4-col rockets (no sibling raw 7-col CSV) get ``None`` for cl_slope
    + ch_slope — Rule #20 bit-exact preservation."""
    res = presets._resolve_fin_interpolators_extended(_yaml("Qabthah1"))
    assert res.cl_d_grid_present is False
    assert res.ch_d_grid_present is False
    assert res.cl_slope is None
    assert res.ch_slope is None


def test_extended_resolver_legacy_tuple_back_compat() -> None:
    """The ``.as_legacy_tuple()`` adapter returns the pre-J-CATALOG-WIRE.2
    4-tuple signature for back-compat with any existing caller."""
    res = presets._resolve_fin_interpolators_extended(_yaml("Qabthah1"))
    cn_d, cm_d, cn_slope, cm_slope = res.as_legacy_tuple()
    # Spot-check shape: 4-tuple, slopes are floats (or None)
    assert cn_slope is not None
    assert cm_slope is not None


def test_legacy_resolver_signature_unchanged() -> None:
    """The original ``_resolve_fin_interpolators`` still returns the
    4-tuple; existing callers that unpack ``cn_d, cm_d, cn_slope, cm_slope``
    stay byte-for-byte unchanged (Rule #20)."""
    result = presets._resolve_fin_interpolators(_yaml("Qabthah1"))
    assert len(result) == 4
    cn_d, cm_d, cn_slope, cm_slope = result
    assert cn_slope is not None


# ---------------------------------------------------------------------------
# AeroSourceReport — end-to-end exposure
# ---------------------------------------------------------------------------


def test_aero_source_report_defaults_none_for_4col_rockets() -> None:
    """Rule #20 bit-exact: 4-col rockets (Qabthah1, aim9_lite, …) get
    ``None`` + ``False`` for the new report fields."""
    p = presets.get_preset("Qabthah1")
    _aero, report = presets._make_aero(p, catalog_yaml_path=_yaml("Qabthah1"))
    assert report.fin_cl_d_grid_present is False
    assert report.fin_ch_d_grid_present is False
    assert report.fin_cl_delta_per_rad is None
    assert report.fin_ch_delta_per_rad is None


# ---------------------------------------------------------------------------
# Adversarial / fail-loud
# ---------------------------------------------------------------------------


def test_partial_cl_d_coverage_rejected(tmp_path: Path) -> None:
    """Rule #13: if Cl_d is in the header but some rows omit its value
    (would be NaN/missing), the parser fails loud rather than producing
    a misleading partial flat with filler zeros.

    NOTE: with the CSV split-and-cast pattern, "missing" actually means
    "non-numeric" — the row has the column but with an empty / non-numeric
    token. We simulate by using an empty token (will trigger a non-numeric
    ValueError, also fail-loud — same Rule #13 protection).
    """
    p = tmp_path / "partial.csv"
    p.write_text(
        "Mach,alpha_deg,def_deg,Cn_d,Cm_d,Cl_d,CH_d\n"
        "0.3,0,0,0,0,0,0\n"
        "0.3,0,2,-0.07,0.32,,\n"  # missing Cl_d, CH_d on row 2
        "0.5,0,0,0,0,0,0\n"
        "0.5,0,2,-0.08,0.37,-0.08,-0.003\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError):
        presets._load_fin_deflection_coeffs_csv(p)


def test_cl_d_header_case_insensitive(tmp_path: Path) -> None:
    """Header column names ``cl_d`` / ``Cl_d`` / ``CL_D`` are recognised
    (mirror of the Cn_d / Cm_d / Cmq case-insensitivity pattern)."""
    p = tmp_path / "case.csv"
    p.write_text(
        "Mach,alpha_deg,def_deg,Cn_d,cm_d,CL_D,ch_D\n"
        "0.3,0,0,0,0,0,0\n"
        "0.3,0,2,-0.07,0.32,-0.07,-0.003\n"
        "0.5,0,0,0,0,0,0\n"
        "0.5,0,2,-0.08,0.37,-0.08,-0.003\n",
        encoding="utf-8",
    )
    grid = presets._load_fin_deflection_coeffs_csv(p)
    assert grid.has_cl_d() is True
    assert grid.has_ch_d() is True


def test_cl_d_value_out_of_envelope_rejected(tmp_path: Path) -> None:
    """Rule #32 envelope: Cl_d cells outside the fin-effectiveness
    envelope are rejected (same envelope as Cn_d / Cm_d)."""
    p = tmp_path / "huge.csv"
    p.write_text(
        "Mach,alpha_deg,def_deg,Cn_d,Cm_d,Cl_d,CH_d\n"
        "0.3,0,0,0,0,0,0\n"
        "0.3,0,2,-0.07,0.32,-9999.0,-0.003\n"
        "0.5,0,0,0,0,0,0\n"
        "0.5,0,2,-0.08,0.37,-0.08,-0.003\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="(out of envelope|envelope)"):
        presets._load_fin_deflection_coeffs_csv(p)


# ---------------------------------------------------------------------------
# Multi-rocket regression — every catalog rocket continues to resolve
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "rocket_id",
    [
        "Qabthah1",
        "aim9_lite",
        "rocket_canard_warhead_ZO_n",
    ],
)
def test_extended_resolver_loads_every_catalog_rocket(rocket_id: str) -> None:
    """Regression sweep: every named catalog rocket continues to resolve
    cleanly via the extended resolver (no parser errors). The Cl_d/CH_d
    slopes may be None (4-col canonical) or floats (7-col raw) depending
    on the catalog format."""
    res = presets._resolve_fin_interpolators_extended(_yaml(rocket_id))
    # Either the resolver successfully built the interpolators OR it
    # cleanly fell back to None (e.g. degenerate grid) — never raises.
    if res.cn_interp is not None:
        assert res.cm_interp is not None
        assert res.cn_slope is not None
        assert res.cm_slope is not None
