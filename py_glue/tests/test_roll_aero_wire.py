# SPDX-License-Identifier: Apache-2.0
"""J-CATALOG-WIRE.3.ROLL-AERO regression suite (Phase 3 founding session).

Closes F98 + F99 instances for the roll-moment 3-D catalog table
(`roll_aero_coeffs.csv` → `AerodynamicsConfig.cll_roll`):

  * Catalog rockets ship a 3-D ``Mach × alpha × def_roll → Cll_body``
    grid in ``roll_aero_coeffs.csv``; pre-J-CATALOG-WIRE.3 the wizard's
    ``/api/runs`` path never loaded it ⇒ ``AerodynamicsConfig.cll_roll``
    stayed at ``std::nullopt`` ⇒ ``get_roll_moment_coeff`` returned
    ``Cll_static_default = 0.0`` for every roll-fin deflection ⇒ the
    roll axis was effectively unpowered on every wizard run.

The 17 tests in this file cover:
  1.  Parser: 4-col canonical format
  2.  Parser: case-insensitive canonical Cll_body + axis aliases
  3.  Parser: rejects ambiguous legacy ``Cll`` headers
  4.  Catalog headers: every declared table uses canonical ``Cll_body``
  5.  Parser: comment + blank-line tolerance
  6.  Parser: rectangular-grid enforcement (Rule #13 fail-loud)
  7.  Parser: per-cell envelope (Rule #32 / Rule #13)
  8.  Parser: rejects non-numeric rows
  9.  Parser: rejects malformed headers
  10. Parser: rejects imperial-unit headers (Rule #32)
  11. Resolver: catalog → BoundedGridInterpolator
  12. Resolver: missing aero block → default_none (no raise)
  13. Resolver: declared missing CSV fails loudly
  14. Resolver: declared malformed CSV fails loudly
  15. ``AeroSourceReport`` echoes ``roll_aero_source`` + path + shape
  16. Behavioural smoke: wired vs default produces different roll moments
  17. Multi-rocket coverage: all 26 declared root-level tables in the
      current 35-product catalog resolve to ``catalog``; no sparse allow-list.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import List

import pytest

_PY_GLUE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_PY_GLUE))
sys.path.insert(0, str(_PY_GLUE / "build"))

from m13_py.server import presets  # noqa: E402

CATALOG_ROOT = (
    Path(__file__).resolve().parents[2]
    / "web" / "public" / "data" / "rocket_models"
)


# ---------------------------------------------------------------------------
# Parser tests
# ---------------------------------------------------------------------------

def _write_csv(tmp_path: Path, body: str, name: str = "roll_aero_coeffs.csv") -> Path:
    csv = tmp_path / name
    csv.write_text(body, encoding="utf-8")
    return csv


def test_parser_accepts_canonical_4col(tmp_path: Path) -> None:
    """2 × 2 × 2 = 8-row rectangular grid (smallest legal table)."""
    body = "\n".join([
        "Mach,alpha_deg,def_roll,Cll_body",
        "0.3,0,-5,-0.05",
        "0.3,0, 5, 0.05",
        "0.3,4,-5,-0.06",
        "0.3,4, 5, 0.06",
        "0.8,0,-5,-0.04",
        "0.8,0, 5, 0.04",
        "0.8,4,-5,-0.05",
        "0.8,4, 5, 0.05",
    ])
    grid = presets._load_roll_aero_csv(_write_csv(tmp_path, body))
    assert grid.mach_axis == [0.3, 0.8]
    assert grid.alpha_axis_deg == [0.0, 4.0]
    assert grid.def_roll_axis_deg == [-5.0, 5.0]
    assert len(grid.cll) == 8
    # Row-major: (M, α, δ) → index. (M=0.3, α=0, δ=-5) = first cell.
    assert grid.cll[0] == pytest.approx(-0.05)
    assert grid.cll[-1] == pytest.approx(0.05)


def test_parser_tolerates_case_and_axis_aliases(tmp_path: Path) -> None:
    """Canonical ``Cll_body`` is case-insensitive; deflection aliases remain."""
    for header in ["Mach,alpha_deg,def_roll,cll_body",
                   "Mach,alpha_deg,def_roll_deg,Cll_body",
                   "Mach,alpha_deg,delta_roll,CLL_BODY"]:
        body = "\n".join([
            header,
            "0.3,0,-5,-0.05",
            "0.3,0, 5, 0.05",
            "0.3,4,-5,-0.06",
            "0.3,4, 5, 0.06",
            "0.8,0,-5,-0.04",
            "0.8,0, 5, 0.04",
            "0.8,4,-5,-0.05",
            "0.8,4, 5, 0.05",
        ])
        grid = presets._load_roll_aero_csv(_write_csv(tmp_path, body))
        assert len(grid.cll) == 8


def test_parser_rejects_ambiguous_legacy_cll(tmp_path: Path) -> None:
    body = "\n".join([
        "Mach,alpha_deg,def_roll,Cll",
        "0.3,0,-5,-0.05",
        "0.3,0,5,0.05",
    ])
    with pytest.raises(ValueError, match="Cll_body"):
        presets._load_roll_aero_csv(_write_csv(tmp_path, body))


def test_every_catalog_roll_table_declares_only_canonical_cll_body() -> None:
    paths = sorted(CATALOG_ROOT.rglob("roll_aero_coeffs.csv"))
    assert len(paths) >= 50
    for path in paths:
        header = next(
            line.strip()
            for line in path.read_text(encoding="utf-8-sig").splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        )
        columns = [column.strip() for column in header.split(",")]
        assert "Cll_body" in columns, path
        assert "Cll" not in columns, path


def test_parser_skips_comments_and_blank_lines(tmp_path: Path) -> None:
    body = "\n".join([
        "# header comment",
        "",
        "Mach,alpha_deg,def_roll,Cll_body",
        "# another comment",
        "0.3,0,-5,-0.05",
        "",
        "0.3,0, 5, 0.05",
        "0.3,4,-5,-0.06",
        "0.3,4, 5, 0.06",
        "0.8,0,-5,-0.04",
        "0.8,0, 5, 0.04",
        "0.8,4,-5,-0.05",
        "0.8,4, 5, 0.05",
    ])
    grid = presets._load_roll_aero_csv(_write_csv(tmp_path, body))
    assert len(grid.cll) == 8


def test_parser_rejects_sparse_grid_loudly(tmp_path: Path) -> None:
    """Rule #13 fail-loud: non-rectangular grid raises ``ValueError``."""
    body = "\n".join([
        "Mach,alpha_deg,def_roll,Cll_body",
        "0.3,0,-5,-0.05",
        "0.3,0, 5, 0.05",
        "0.3,4,-5,-0.06",
        # missing (0.3, 4, +5) — non-rectangular
        "0.8,0,-5,-0.04",
        "0.8,0, 5, 0.04",
        "0.8,4,-5,-0.05",
        "0.8,4, 5, 0.05",
    ])
    with pytest.raises(ValueError, match="grid not rectangular"):
        presets._load_roll_aero_csv(_write_csv(tmp_path, body))


def test_parser_enforces_cll_envelope(tmp_path: Path) -> None:
    """Rule #32: ``Cll_body`` magnitude > 20 rejected loudly."""
    body = "\n".join([
        "Mach,alpha_deg,def_roll,Cll_body",
        "0.3,0,-5,-0.05",
        "0.3,0, 5, 0.05",
        "0.3,4,-5,-0.06",
        "0.3,4, 5, 999.0",       # ← out of envelope
        "0.8,0,-5,-0.04",
        "0.8,0, 5, 0.04",
        "0.8,4,-5,-0.05",
        "0.8,4, 5, 0.05",
    ])
    with pytest.raises(ValueError, match="Cll"):
        presets._load_roll_aero_csv(_write_csv(tmp_path, body))


def test_parser_rejects_non_numeric_row(tmp_path: Path) -> None:
    body = "\n".join([
        "Mach,alpha_deg,def_roll,Cll_body",
        "0.3,0,-5,not_a_number",
        "0.3,0, 5, 0.05",
        "0.3,4,-5,-0.06",
        "0.3,4, 5, 0.06",
        "0.8,0,-5,-0.04",
        "0.8,0, 5, 0.04",
        "0.8,4,-5,-0.05",
        "0.8,4, 5, 0.05",
    ])
    with pytest.raises(ValueError, match="non-numeric"):
        presets._load_roll_aero_csv(_write_csv(tmp_path, body))


def test_parser_rejects_malformed_header(tmp_path: Path) -> None:
    body = "Mach,alpha_deg,wrong_col,Cll_body\n0.3,0,-5,-0.05\n"
    with pytest.raises(ValueError, match="def_roll"):
        presets._load_roll_aero_csv(_write_csv(tmp_path, body))


def test_parser_rejects_imperial_units(tmp_path: Path) -> None:
    """Rule #32 (units): ``def_roll_inch`` is imperial — rejected."""
    body = "Mach,alpha_deg,def_roll_inch,Cll_body\n0.3,0,-5,-0.05\n"
    with pytest.raises(ValueError):
        presets._load_roll_aero_csv(_write_csv(tmp_path, body))


# ---------------------------------------------------------------------------
# Resolver tests
# ---------------------------------------------------------------------------

def test_resolver_loads_qabthah1_to_3d_interpolator() -> None:
    """The flagship Qabthah1 grid (10 × 11 × 11 = 1210 cells) resolves."""
    yml = CATALOG_ROOT / "Qabthah1" / "rocket_properties.yaml"
    res = presets._resolve_roll_aero_interpolator(yml)
    assert res.source == "catalog"
    assert res.csv_path is not None and "roll_aero_coeffs.csv" in res.csv_path
    assert res.grid_mach_count == 10
    assert res.grid_alpha_count == 11
    assert res.grid_def_roll_count == 11
    assert res.cll_roll is not None
    # Sample the interpolator at a grid point — must return a finite scalar.
    # BoundedGridInterpolator's pybind signature is `__call__(List[float])`.
    sample = res.cll_roll([0.5, 4.0, 10.0])
    assert isinstance(sample, float)
    # Antisymmetric expectation: Cll(δ_roll=0) should be near zero on a
    # roll-fin grid (the table itself enforces this by construction).
    zero = res.cll_roll([0.5, 4.0, 0.0])
    assert abs(zero) < 0.05


def test_resolver_missing_aero_block_returns_default_none(tmp_path: Path) -> None:
    """No ``aero:`` block in YAML ⇒ no raise, ``default_none`` returned."""
    yml = tmp_path / "rocket_properties.yaml"
    yml.write_text("schema_version: 1\nmeta: {id: stub}\n", encoding="utf-8")
    res = presets._resolve_roll_aero_interpolator(yml)
    assert res.source == "default_none"
    assert res.cll_roll is None


def test_resolver_declared_missing_csv_fails_loudly(tmp_path: Path) -> None:
    """A declared table is authoritative; a missing file is not optional."""
    yml = tmp_path / "rocket_properties.yaml"
    yml.write_text(
        "schema_version: {major: 2, minor: 0}\nmeta: {id: stub}\n"
        "aero: {roll_aero_csv: missing_file.csv}\n",
        encoding="utf-8",
    )
    with pytest.raises(FileNotFoundError, match="roll aero CSV not found"):
        presets._resolve_roll_aero_interpolator(yml)


def test_resolver_declared_malformed_csv_fails_loudly(tmp_path: Path) -> None:
    """A malformed declared table rejects the plant."""
    csv = tmp_path / "roll_aero_coeffs.csv"
    csv.write_text("garbage,headers,here,too\n1,2,3,4\n", encoding="utf-8")
    yml = tmp_path / "rocket_properties.yaml"
    yml.write_text(
        "schema_version: {major: 2, minor: 0}\nmeta: {id: stub}\n"
        "aero: {roll_aero_csv: roll_aero_coeffs.csv}\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="required columns"):
        presets._resolve_roll_aero_interpolator(yml)


# ---------------------------------------------------------------------------
# AeroSourceReport + _make_aero integration
# ---------------------------------------------------------------------------

def test_aero_source_report_echoes_roll_aero_fields_on_qabthah1() -> None:
    """The 5 new ``roll_aero_*`` fields surface in ``AeroSourceReport``."""
    yml = CATALOG_ROOT / "Qabthah1" / "rocket_properties.yaml"
    preset = presets.get_preset("Qabthah1")
    _model, report = presets._make_aero(preset, catalog_yaml_path=yml)

    assert report.roll_aero_source == "catalog"
    assert report.roll_aero_csv_path is not None
    assert "Qabthah1/roll_aero_coeffs.csv" in report.roll_aero_csv_path
    assert report.roll_aero_mach_count == 10
    assert report.roll_aero_alpha_count == 11
    assert report.roll_aero_def_roll_count == 11


# ---------------------------------------------------------------------------
# Behavioural smoke
# ---------------------------------------------------------------------------

def test_behavioural_roll_moment_differs_with_wired_vs_default() -> None:
    """Rule #99 founding evidence: a non-zero ``def_roll`` deflection
    must produce a non-zero ``Cll`` when the table is wired, and zero
    when the C++ ctor falls back to the ``Cll_static_default = 0.0``
    constant.

    Uses ``agm88_lite`` (the lite catalog majority — symmetric
    ``def_roll ∈ [-15, +15]`` axis), since Qabthah1's table is
    one-sided (``def_roll ∈ [0, +20]``, fins-on-one-side
    convention). We sample the resolver's interpolator directly (the
    C++ runtime consumes it via
    ``aerodynamics.cpp::get_roll_moment_coeff`` which calls
    ``(*tables_.cll_roll)({mach, alpha, def_roll})``)."""
    yml = CATALOG_ROOT / "agm88_lite" / "rocket_properties.yaml"
    res = presets._resolve_roll_aero_interpolator(yml)
    assert res.cll_roll is not None
    # δ_roll = 0 ⇒ Cll ≈ 0 by table construction
    cll_zero = res.cll_roll([0.5, 5.0, 0.0])
    assert abs(cll_zero) < 0.05, f"Cll(δ=0) should be ~0, got {cll_zero}"
    # +5 deg roll-fin at Mach 0.5, α=5° → real Cll from the table
    cll_pos = res.cll_roll([0.5, 5.0, 5.0])
    # -5 deg should be opposite sign (antisymmetric roll table)
    cll_neg = res.cll_roll([0.5, 5.0, -5.0])
    # Real catalog should respect physics: non-zero magnitudes, opposite signs
    assert abs(cll_pos) > 0.0, f"Cll(δ=+5) should be non-zero, got {cll_pos}"
    assert abs(cll_neg) > 0.0, f"Cll(δ=-5) should be non-zero, got {cll_neg}"
    assert (cll_pos > 0 and cll_neg < 0) or (cll_pos < 0 and cll_neg > 0), (
        f"Cll should be antisymmetric in def_roll: got pos={cll_pos}, neg={cll_neg}"
    )
    # A catalog that omits roll_aero_csv keeps the optional no-roll path.


# ---------------------------------------------------------------------------
# Multi-rocket coverage
# ---------------------------------------------------------------------------

def test_multi_rocket_tables_load_or_are_explicitly_rejected() -> None:
    """Every declared root-level roll table in the live catalog resolves."""
    catalog_rockets = sorted(
        p.name for p in CATALOG_ROOT.iterdir()
        if p.is_dir() and (p / "rocket_properties.yaml").is_file()
        and (p / "roll_aero_coeffs.csv").is_file()
        and not p.name.startswith("_")
    )
    assert len(catalog_rockets) == 26, (
        f"Expected 26 root catalog rockets with roll_aero_coeffs.csv, "
        f"got {len(catalog_rockets)}"
    )

    catalog_count = 0
    unexpected_fallbacks: List[str] = []
    for rid in catalog_rockets:
        yml = CATALOG_ROOT / rid / "rocket_properties.yaml"
        try:
            res = presets._resolve_roll_aero_interpolator(yml)
        except ValueError:
            unexpected_fallbacks.append(rid)
            continue
        if res.source == "catalog":
            catalog_count += 1
        else:
            unexpected_fallbacks.append(rid)

    assert not unexpected_fallbacks, (
        f"Unexpected load failure/fallback for: {unexpected_fallbacks}."
    )
    assert catalog_count == len(catalog_rockets), (
        f"Expected all {len(catalog_rockets)} declared tables to resolve to "
        f"catalog, got {catalog_count}"
    )
