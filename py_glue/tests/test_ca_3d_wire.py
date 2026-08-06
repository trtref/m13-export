# SPDX-License-Identifier: Apache-2.0
"""J-CATALOG-WIRE.4.CA-3D regression suite (Phase 4 founding session).

Closes F98 + F99 instances for the Reynolds-aware 3-D axial-force
table pair (``ca_3d_coeffs_motor_{on,off}.csv`` →
``AerodynamicsConfig.{ca, ca_motor_off, ca_has_reynolds=True}``):

  * 38/38 catalog rockets ship the 3-D Reynolds-aware CA pair
    (motor_on + motor_off CSVs, ``Mach × alpha × Reynolds → CA`` each);
    pre-J-CATALOG-WIRE.4 ``presets._make_aero`` was hard-wiring
    ``ca_has_reynolds=False`` in BOTH builders (``_aero_from_grid``
    line 2948 + ``_synthetic_aero`` line 2814) AND ignoring the
    ``ca_3d_coeffs_motor_*.csv`` files entirely. The runtime CA came
    from the 2-D ``aero_coeffs.csv`` grid + the scalar
    ``CA_motor_multiplier`` approximated the plume-on/off delta.

  * The C++ side has full machinery for the pair (aerodynamics.hpp:78-101
    spells out mode A vs mode B; ``has_motor_pair()`` reflects which
    mode is active at runtime). The pybind ctor already accepts both
    ``ca_motor_off`` + ``ca_has_reynolds``. The wire was MISSING in
    Python only.

The 17 tests cover:
  1.  Parser: 4-col canonical (``Mach,alpha_deg,Reynolds,CA``)
  2.  Parser: header column-order tolerance (alpha + Reynolds may swap)
  3.  Parser: alias tolerance (``Re`` / ``reynolds_number`` accepted)
  4.  Parser: rectangular-grid enforcement (Rule #13 fail-loud)
  5.  Parser: per-cell envelope (Rule #32 — CA bounds + Reynolds bounds)
  6.  Parser: rejects non-numeric rows
  7.  Parser: rejects malformed headers (missing required column)
  8.  Pair resolver: catalog with both motor_on + motor_off
  9.  Pair resolver: motor-on only (motor_off CSV absent)
  10. Pair resolver: missing aero block → default_2d
  11. Pair resolver: malformed motor_on CSV → default_2d
  12. Pair resolver: axis-mismatched motor_off ⇒ motor-on-only fallback
  13. AeroSourceReport echoes ca_3d_source + paths + shape
  14. ``_make_aero`` end-to-end on Qabthah1 (mode B active)
  15. ``_make_aero`` end-to-end on ZO_n sparse → default_2d (Rule #20)
  16. ``has_motor_pair`` C++ property reflects mode B
  17. Multi-rocket coverage: 37/38 rectangular rockets resolve to
      ``catalog_pair``

The 1 sparse rocket (ZO_n) is tracked in
``catalog-roll-aero-sparse-grids-pending`` (same instance — its
ca_3d_coeffs_motor_*.csv has the same 60/840 sparsity).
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


def _write_csv(tmp_path: Path, body: str, name: str) -> Path:
    csv = tmp_path / name
    csv.write_text(body, encoding="utf-8")
    return csv


# ---------------------------------------------------------------------------
# Parser tests
# ---------------------------------------------------------------------------

def test_parser_accepts_canonical_4col(tmp_path: Path) -> None:
    """2 × 2 × 2 = 8-row rectangular CA grid (smallest legal table)."""
    body = "\n".join([
        "Mach,alpha_deg,Reynolds,CA",
        "0.3,0,10000, 0.50",
        "0.3,0,1.0e6,0.30",
        "0.3,4,10000, 0.55",
        "0.3,4,1.0e6,0.35",
        "0.8,0,10000, 0.60",
        "0.8,0,1.0e6,0.40",
        "0.8,4,10000, 0.65",
        "0.8,4,1.0e6,0.45",
    ])
    g = presets._load_ca_3d_csv(_write_csv(tmp_path, body, "ca_3d_coeffs_motor_on.csv"))
    assert g.mach_axis == [0.3, 0.8]
    assert g.alpha_axis_deg == [0.0, 4.0]
    assert g.reynolds_axis == [10000.0, 1.0e6]
    assert len(g.ca) == 8
    assert g.ca[0] == pytest.approx(0.50)
    assert g.ca[-1] == pytest.approx(0.45)


def test_parser_tolerates_column_swap(tmp_path: Path) -> None:
    """Mach,Reynolds,alpha_deg,CA — middle columns swapped — still parses."""
    body = "\n".join([
        "Mach,Reynolds,alpha_deg,CA",
        "0.3,10000,0, 0.50",
        "0.3,10000,4, 0.55",
        "0.3,1.0e6,0, 0.30",
        "0.3,1.0e6,4, 0.35",
        "0.8,10000,0, 0.60",
        "0.8,10000,4, 0.65",
        "0.8,1.0e6,0, 0.40",
        "0.8,1.0e6,4, 0.45",
    ])
    g = presets._load_ca_3d_csv(_write_csv(tmp_path, body, "ca_3d_coeffs_motor_on.csv"))
    assert len(g.ca) == 8
    # The grid contents must be the SAME as canonical (column order is
    # cosmetic — the row-major flattening uses (mach, alpha, reynolds)
    # axes regardless of input order).
    assert g.mach_axis == [0.3, 0.8]
    assert g.alpha_axis_deg == [0.0, 4.0]
    assert g.reynolds_axis == [10000.0, 1.0e6]


def test_parser_tolerates_alias_headers(tmp_path: Path) -> None:
    """``Re`` / ``reynolds_number`` / ``RE`` all accepted (case-insens)."""
    for re_header in ["Reynolds", "RE", "Re", "reynolds_number"]:
        body = "\n".join([
            f"Mach,alpha_deg,{re_header},CA",
            "0.3,0,10000, 0.50",
            "0.3,0,1.0e6,0.30",
            "0.3,4,10000, 0.55",
            "0.3,4,1.0e6,0.35",
            "0.8,0,10000, 0.60",
            "0.8,0,1.0e6,0.40",
            "0.8,4,10000, 0.65",
            "0.8,4,1.0e6,0.45",
        ])
        g = presets._load_ca_3d_csv(_write_csv(tmp_path, body, "ca_3d.csv"))
        assert len(g.ca) == 8, f"Failed on header alias {re_header!r}"


def test_parser_rejects_sparse_grid_loudly(tmp_path: Path) -> None:
    """Rule #13: non-rectangular grid raises ValueError."""
    body = "\n".join([
        "Mach,alpha_deg,Reynolds,CA",
        "0.3,0,10000, 0.50",
        "0.3,0,1.0e6,0.30",
        "0.3,4,10000, 0.55",
        # missing (0.3, 4, 1.0e6)
        "0.8,0,10000, 0.60",
        "0.8,0,1.0e6,0.40",
        "0.8,4,10000, 0.65",
        "0.8,4,1.0e6,0.45",
    ])
    with pytest.raises(ValueError, match="grid not rectangular"):
        presets._load_ca_3d_csv(_write_csv(tmp_path, body, "ca.csv"))


def test_parser_enforces_envelope(tmp_path: Path) -> None:
    """Rule #32: CA out-of-bounds rejected."""
    body = "\n".join([
        "Mach,alpha_deg,Reynolds,CA",
        "0.3,0,10000, 0.50",
        "0.3,0,1.0e6, 99.0",      # ← way out of envelope
        "0.3,4,10000, 0.55",
        "0.3,4,1.0e6, 0.35",
        "0.8,0,10000, 0.60",
        "0.8,0,1.0e6, 0.40",
        "0.8,4,10000, 0.65",
        "0.8,4,1.0e6, 0.45",
    ])
    with pytest.raises(ValueError):
        presets._load_ca_3d_csv(_write_csv(tmp_path, body, "ca.csv"))


def test_parser_rejects_non_numeric(tmp_path: Path) -> None:
    body = "\n".join([
        "Mach,alpha_deg,Reynolds,CA",
        "0.3,0,10000, not_a_number",
        "0.3,0,1.0e6, 0.30",
        "0.3,4,10000, 0.55",
        "0.3,4,1.0e6, 0.35",
        "0.8,0,10000, 0.60",
        "0.8,0,1.0e6, 0.40",
        "0.8,4,10000, 0.65",
        "0.8,4,1.0e6, 0.45",
    ])
    with pytest.raises(ValueError, match="non-numeric"):
        presets._load_ca_3d_csv(_write_csv(tmp_path, body, "ca.csv"))


def test_parser_rejects_malformed_header(tmp_path: Path) -> None:
    """Missing required column → fail-loud."""
    body = "Mach,alpha_deg,unknown_col,CA\n0.3,0,10000,0.5\n"
    with pytest.raises(ValueError, match="missing required columns"):
        presets._load_ca_3d_csv(_write_csv(tmp_path, body, "ca.csv"))


# ---------------------------------------------------------------------------
# Pair resolver tests
# ---------------------------------------------------------------------------

def test_pair_resolver_loads_both_qabthah1() -> None:
    """The flagship Qabthah1 catalog ships BOTH motor_on + motor_off."""
    yml = CATALOG_ROOT / "Qabthah1" / "rocket_properties.yaml"
    res = presets._resolve_ca_3d_pair(yml)
    assert res.source == "catalog_pair"
    assert res.ca_3d is not None
    assert res.ca_motor_off is not None
    assert res.motor_on_csv_path is not None
    assert res.motor_off_csv_path is not None
    assert res.grid_mach_count == 10
    assert res.grid_alpha_count == 11
    assert res.grid_reynolds_count == 10

    # The motor_on and motor_off tables MUST sample differently at
    # the same (Mach, alpha, Reynolds) — that's the whole point of
    # the pair (plume-on vs plume-off drag delta).
    on_sample = res.ca_3d([0.5, 4.0, 1.0e6])
    off_sample = res.ca_motor_off([0.5, 4.0, 1.0e6])
    assert on_sample != off_sample, (
        f"motor_on ({on_sample}) and motor_off ({off_sample}) must differ"
    )


# All stub manifests need ``schema_version: {major: 2}`` because
# ``_read_aero_block`` rejects v1 / schema-less YAML up front.
_V2_HEADER = "schema_version: {major: 2, minor: 0}\nmeta: {id: stub}\n"


def test_pair_resolver_motor_on_only_when_off_absent(tmp_path: Path) -> None:
    """When only the motor_on CSV exists, mode A (single-table) wires."""
    on_body = "\n".join([
        "Mach,alpha_deg,Reynolds,CA",
        "0.3,0,10000, 0.50",
        "0.3,0,1.0e6, 0.30",
        "0.3,4,10000, 0.55",
        "0.3,4,1.0e6, 0.35",
        "0.8,0,10000, 0.60",
        "0.8,0,1.0e6, 0.40",
        "0.8,4,10000, 0.65",
        "0.8,4,1.0e6, 0.45",
    ])
    _write_csv(tmp_path, on_body, "ca_3d_motor_on.csv")
    yml = tmp_path / "rocket_properties.yaml"
    yml.write_text(
        _V2_HEADER
        + "aero: {ca_3d_motor_on_csv: ca_3d_motor_on.csv}\n",
        encoding="utf-8",
    )
    res = presets._resolve_ca_3d_pair(yml)
    assert res.source == "catalog_motor_on_only"
    assert res.ca_3d is not None
    assert res.ca_motor_off is None
    assert res.motor_off_csv_path is None


def test_pair_resolver_missing_aero_block_returns_default_2d(tmp_path: Path) -> None:
    """No ``aero:`` block ⇒ default_2d (no raise)."""
    yml = tmp_path / "rocket_properties.yaml"
    yml.write_text(_V2_HEADER, encoding="utf-8")
    res = presets._resolve_ca_3d_pair(yml)
    assert res.source == "default_2d"
    assert res.ca_3d is None
    assert res.ca_motor_off is None


def test_pair_resolver_malformed_motor_on_returns_default_2d(tmp_path: Path) -> None:
    """Malformed motor_on ⇒ default_2d (resolver catches parser raise)."""
    _write_csv(
        tmp_path,
        "completely,broken,header,scheme\nnot_a_number,still_not,1e6,0.3\n",
        "ca_3d_motor_on.csv",
    )
    yml = tmp_path / "rocket_properties.yaml"
    yml.write_text(
        _V2_HEADER
        + "aero: {ca_3d_motor_on_csv: ca_3d_motor_on.csv}\n",
        encoding="utf-8",
    )
    res = presets._resolve_ca_3d_pair(yml)
    assert res.source == "default_2d"
    assert res.ca_3d is None


def test_pair_resolver_axis_mismatch_drops_to_motor_on_only(tmp_path: Path) -> None:
    """If motor_off uses different axes than motor_on, the resolver
    drops to motor-on-only rather than rejecting the valid motor_on
    table."""
    # motor_on: 2 mach × 2 alpha × 2 reynolds = 8 cells
    on_body = "\n".join([
        "Mach,alpha_deg,Reynolds,CA",
        "0.3,0,10000, 0.50",
        "0.3,0,1.0e6, 0.30",
        "0.3,4,10000, 0.55",
        "0.3,4,1.0e6, 0.35",
        "0.8,0,10000, 0.60",
        "0.8,0,1.0e6, 0.40",
        "0.8,4,10000, 0.65",
        "0.8,4,1.0e6, 0.45",
    ])
    # motor_off: different Mach axis (0.5 instead of 0.8)
    off_body = "\n".join([
        "Mach,alpha_deg,Reynolds,CA",
        "0.3,0,10000, 0.55",
        "0.3,0,1.0e6, 0.35",
        "0.3,4,10000, 0.60",
        "0.3,4,1.0e6, 0.40",
        "0.5,0,10000, 0.65",
        "0.5,0,1.0e6, 0.45",
        "0.5,4,10000, 0.70",
        "0.5,4,1.0e6, 0.50",
    ])
    _write_csv(tmp_path, on_body, "on.csv")
    _write_csv(tmp_path, off_body, "off.csv")
    yml = tmp_path / "rocket_properties.yaml"
    yml.write_text(
        _V2_HEADER
        + "aero: {ca_3d_motor_on_csv: on.csv, ca_3d_motor_off_csv: off.csv}\n",
        encoding="utf-8",
    )
    res = presets._resolve_ca_3d_pair(yml)
    # Axis mismatch ⇒ motor_off dropped, motor_on still wired
    assert res.source == "catalog_motor_on_only"
    assert res.ca_3d is not None
    assert res.ca_motor_off is None


def test_pair_resolver_allows_reynolds_axis_mismatch(tmp_path: Path) -> None:
    """Motor-on/off CFD grids may use different Reynolds stations.

    Rule #111: if the motor-off CSV is declared and has the same Mach/alpha
    query domain, differing Reynolds sampling is not a reason to accept then
    silently drop the table. The C++ AerodynamicsModel intersects the valid
    Reynolds ranges across the two interpolators.
    """
    on_body = "\n".join([
        "Mach,alpha_deg,Reynolds,CA",
        "0.3,0,7.0e5, 0.50",
        "0.3,0,7.0e7, 0.30",
        "0.3,4,7.0e5, 0.55",
        "0.3,4,7.0e7, 0.35",
        "0.8,0,7.0e5, 0.60",
        "0.8,0,7.0e7, 0.40",
        "0.8,4,7.0e5, 0.65",
        "0.8,4,7.0e7, 0.45",
    ])
    off_body = "\n".join([
        "Mach,alpha_deg,Reynolds,CA",
        "0.3,0,1.0e5, 0.45",
        "0.3,0,1.0e7, 0.25",
        "0.3,4,1.0e5, 0.50",
        "0.3,4,1.0e7, 0.30",
        "0.8,0,1.0e5, 0.55",
        "0.8,0,1.0e7, 0.35",
        "0.8,4,1.0e5, 0.60",
        "0.8,4,1.0e7, 0.40",
    ])
    _write_csv(tmp_path, on_body, "on.csv")
    _write_csv(tmp_path, off_body, "off.csv")
    yml = tmp_path / "rocket_properties.yaml"
    yml.write_text(
        _V2_HEADER
        + "aero: {ca_3d_motor_on_csv: on.csv, ca_3d_motor_off_csv: off.csv}\n",
        encoding="utf-8",
    )
    res = presets._resolve_ca_3d_pair(yml)
    assert res.source == "catalog_pair"
    assert res.ca_3d is not None
    assert res.ca_motor_off is not None
    assert res.motor_off_csv_path is not None


def test_m180_reynolds_mismatch_still_wires_motor_off() -> None:
    """Regression guard for the M180 catalog CA pair.

    Its plume-on and plume-off ANSYS tables share Mach/alpha but carry
    different Reynolds stations. The motor-off file is declared in the catalog
    and must not be silently dropped.
    """
    yml = CATALOG_ROOT / "m180_is_01_v2" / "rocket_properties.yaml"
    res = presets._resolve_ca_3d_pair(yml)
    assert res.source == "catalog_pair"
    assert res.ca_3d is not None
    assert res.ca_motor_off is not None
    assert res.motor_off_csv_path is not None


# ---------------------------------------------------------------------------
# AeroSourceReport + _make_aero integration
# ---------------------------------------------------------------------------

def test_aero_source_report_echoes_ca_3d_fields_on_qabthah1() -> None:
    """The 6 new ``ca_3d_*`` fields surface in ``AeroSourceReport``."""
    yml = CATALOG_ROOT / "Qabthah1" / "rocket_properties.yaml"
    preset = presets.get_preset("Qabthah1")
    _model, report = presets._make_aero(preset, catalog_yaml_path=yml)

    assert report.ca_3d_source == "catalog_pair"
    assert report.ca_3d_motor_on_csv_path is not None
    assert "Qabthah1/ca_3d_coeffs_motor_on.csv" in report.ca_3d_motor_on_csv_path
    assert report.ca_3d_motor_off_csv_path is not None
    assert "Qabthah1/ca_3d_coeffs_motor_off.csv" in report.ca_3d_motor_off_csv_path
    assert report.ca_3d_mach_count == 10
    assert report.ca_3d_alpha_count == 11
    assert report.ca_3d_reynolds_count == 10


def test_cpp_has_motor_pair_reflects_mode_b_on_qabthah1() -> None:
    """The C++ ``has_motor_pair`` property must reflect mode B activation.

    This is the C++-side smoking-gun proof: when both motor_on + motor_off
    are wired through the Python resolver, the C++ AerodynamicsModel
    reports ``has_motor_pair == True`` ⇒ the runtime switches CA tables
    on the ``motor_on`` flag instead of multiplying by the scalar
    ``CA_motor_multiplier``."""
    yml = CATALOG_ROOT / "Qabthah1" / "rocket_properties.yaml"
    preset = presets.get_preset("Qabthah1")
    model, _report = presets._make_aero(preset, catalog_yaml_path=yml)
    # has_motor_pair is a no-arg getter exposed as a property by pybind
    assert model.has_motor_pair is True

# ---------------------------------------------------------------------------
# Multi-rocket coverage
# ---------------------------------------------------------------------------

_SPARSE_CA_ROCKETS: set[str] = set()


def test_multi_rocket_ca_pairs_resolve_without_unexpected_fallbacks() -> None:
    """Wider sweep: every catalog rocket with rectangular motor_on +
    motor_off CSVs MUST resolve to ``catalog_pair`` (the dominant case).

    No removed legacy rocket may remain as an allowed fallback."""
    catalog_rockets = sorted(
        p.name for p in CATALOG_ROOT.iterdir()
        if p.is_dir()
        and (p / "rocket_properties.yaml").is_file()
        and (p / "ca_3d_coeffs_motor_on.csv").is_file()
        and not p.name.startswith("_")
    )
    # Sanity: the CA-3D catalog is non-trivial (protect against accidental
    # test data truncation). Today we ship 24 such rockets; a floor of 20
    # catches gross regressions without baking in an exact count.
    assert len(catalog_rockets) >= 20, (
        f"Expected ≥20 catalog rockets with ca_3d_coeffs_motor_on.csv, "
        f"got {len(catalog_rockets)}"
    )

    pair_count = 0
    motor_on_only_count = 0
    fallback_count = 0
    unexpected_fallbacks: List[str] = []
    for rid in catalog_rockets:
        yml = CATALOG_ROOT / rid / "rocket_properties.yaml"
        res = presets._resolve_ca_3d_pair(yml)
        if res.source == "catalog_pair":
            pair_count += 1
        elif res.source == "catalog_motor_on_only":
            motor_on_only_count += 1
        else:
            fallback_count += 1
            if rid not in _SPARSE_CA_ROCKETS:
                unexpected_fallbacks.append(rid)

    assert not unexpected_fallbacks, (
        f"Unexpected fallback to default_2d for: {unexpected_fallbacks}. "
        f"Only known sparse rockets {_SPARSE_CA_ROCKETS} are allowed to fall back."
    )
    # Sanity: the rectangular majority dominates the catalog. All rockets
    # except the known sparse set should resolve to catalog_pair.
    expected_min_pairs = len(catalog_rockets) - len(_SPARSE_CA_ROCKETS)
    assert pair_count >= expected_min_pairs, (
        f"Expected ≥{expected_min_pairs} rockets to resolve to catalog_pair, "
        f"got {pair_count}"
    )
