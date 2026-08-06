# SPDX-License-Identifier: Apache-2.0
"""tools/adapt_fin_deflection_csv_3d_to_2d.py — adapter test suite (J-GS.5.4).

Locks the behaviour the adapter MUST preserve so the H3 CSV-schema
follow-up doesn't regress when a future session extends the adapter
(e.g. to cover a wrong-axis 4-column fixture if the operator later
supplies the missing axis and sign convention).

Coverage:

  * **convert_csv** classifies + transforms each documented schema:
      - 3-D `(Mach,alpha,delta,CNd,CMd)` → 2-D mean-over-alpha
      - 3-D with extra columns `(... ,Cn_d,Cm_d,Cl_d,CH_d)` → 2-D
        (extras ignored, lowercase aliases honoured)
      - 3-D with renamed delta column (`def_pitch`) → 2-D
      - 2-D `(Mach,delta_deg,CNd,CMd)` symmetric ±δ → fold to +|δ|
      - 2-D already canonical → passthrough (no fold)

  * **Rule #36** — adapter NEVER fabricates values; the fold uses
    `statistics.fmean` on existing rows.

  * **Rule #13** — non-rectangular grids fail loud with an explicit
    diagnostic (no silent NaN injection).

  * **Schema parity** — output passes the
    `_load_fin_deflection_coeffs_csv` parser the design tool uses.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_TOOL = _REPO_ROOT / "tools" / "adapt_fin_deflection_csv_3d_to_2d.py"

_spec = importlib.util.spec_from_file_location("adapt_fin_deflection_csv", _TOOL)
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)  # type: ignore[union-attr]


# ── classifier / shape rows ─────────────────────────────────────────
def test_3d_canonical_columns_classified() -> None:
    """ph2_n-shape: `(Mach,alpha_deg,delta_deg,CNd,CMd)` 5-col 3-D."""
    schema, idx = _mod._classify_source(
        ["Mach", "alpha_deg", "delta_deg", "CNd", "CMd"]
    )
    assert schema == "3d"
    assert idx == {"mach": 0, "alpha": 1, "delta": 2, "cn": 3, "cm": 4}


def test_3d_extended_columns_extras_ignored() -> None:
    """Gehad1-shape: 7-col with `Cl_d,CH_d` extras + underscored coeffs."""
    schema, idx = _mod._classify_source(
        ["Mach", "alpha_deg", "def_deg", "Cn_d", "Cm_d", "Cl_d", "CH_d"]
    )
    assert schema == "3d"
    assert idx["delta"] == 2  # def_deg
    assert idx["cn"] == 3     # Cn_d
    assert idx["cm"] == 4     # Cm_d


def test_3d_with_def_pitch_alias() -> None:
    """s_1_SMALL-shape: `def_pitch` accepted as delta-column alias."""
    schema, idx = _mod._classify_source(
        ["Mach", "alpha_deg", "def_pitch", "Cnd", "Cmd"]
    )
    assert schema == "3d"
    assert idx["delta"] == 2


def test_2d_canonical_classified() -> None:
    """Sa_r-shape: 4-col `(Mach,delta_deg,CNd,CMd)` 2-D."""
    schema, idx = _mod._classify_source(["Mach", "delta_deg", "CNd", "CMd"])
    assert schema == "2d_canonical"
    assert "alpha" not in idx
    assert idx == {"mach": 0, "delta": 1, "cn": 2, "cm": 3}


def test_classifier_rejects_wrong_axis_4col() -> None:
    """Wrong-axis fixture: `(Mach,alpha_deg,CNd,CMd)` 4-col,
    no delta token → unrecognised, must fail loud."""
    with pytest.raises(ValueError, match="unrecognised header"):
        _mod._classify_source(["Mach", "alpha_deg", "CNd", "CMd"])


def test_classifier_rejects_missing_cn_cm() -> None:
    with pytest.raises(ValueError, match="unrecognised header"):
        _mod._classify_source(["Mach", "delta_deg", "X", "Y"])


# ── symmetric-fold detection ────────────────────────────────────────
def test_detect_symmetric_2d_true_when_both_signs() -> None:
    """Sa_r data: every (Mach, +δ) has a (Mach, -δ) sibling."""
    rows = [
        (0.5, -4.0, 0.01, 0.10),
        (0.5,  0.0, 0.00, 0.00),
        (0.5, +4.0, 0.01, 0.10),
        (1.0, -4.0, 0.02, 0.20),
        (1.0,  0.0, 0.00, 0.00),
        (1.0, +4.0, 0.02, 0.20),
    ]
    assert _mod._detect_symmetric_2d(rows) is True


def test_detect_symmetric_2d_false_when_positive_only() -> None:
    rows = [
        (0.5, 0.0, 0.00, 0.00),
        (0.5, 4.0, 0.01, 0.10),
        (1.0, 0.0, 0.00, 0.00),
        (1.0, 4.0, 0.02, 0.20),
    ]
    assert _mod._detect_symmetric_2d(rows) is False


# ── transforms preserve data (no fabrication) ──────────────────────
def test_3d_collapse_means_over_alpha() -> None:
    """Two alpha samples at the same (Mach,delta) → output is their mean."""
    rows_3d = [
        (0.5, 0.0, 2.0, 0.10, 0.50),
        (0.5, 4.0, 2.0, 0.20, 0.60),   # alpha=4 mean partner
        (0.5, 0.0, 4.0, 0.30, 0.70),
        (0.5, 4.0, 4.0, 0.50, 0.90),   # alpha=4 mean partner
    ]
    out = _mod._collapse_3d_to_2d(rows_3d)
    # 1 Mach × 2 delta = 2 rows after collapse
    assert len(out) == 2
    out_by_key = {(m, d): (cn, cm) for (m, d, cn, cm) in out}
    cn, cm = out_by_key[(0.5, 2.0)]
    assert cn == pytest.approx((0.10 + 0.20) / 2)
    assert cm == pytest.approx((0.50 + 0.60) / 2)
    cn, cm = out_by_key[(0.5, 4.0)]
    assert cn == pytest.approx((0.30 + 0.50) / 2)
    assert cm == pytest.approx((0.70 + 0.90) / 2)


def test_3d_collapse_rejects_non_rectangular() -> None:
    """ZO_n-shape: sparse 3-D grid → adapter must fail loud."""
    # 2 Mach × 2 delta = 4 cells expected, but only 3 present
    rows_3d = [
        (0.5, 0.0, 2.0, 0.10, 0.50),
        (0.5, 0.0, 4.0, 0.20, 0.60),
        (1.0, 0.0, 2.0, 0.30, 0.70),
        # (1.0, 0.0, 4.0, ...) missing → sparse
    ]
    with pytest.raises(ValueError, match="non-rectangular Mach×delta grid"):
        _mod._collapse_3d_to_2d(rows_3d)


def test_2d_symmetric_fold_averages_pos_and_neg() -> None:
    """Sa_r-shape: ±|δ| pairs averaged into +|δ| only — output uses |δ| rows."""
    rows_2d = [
        (0.5, -4.0, 0.020, 0.18),
        (0.5,  0.0, 0.000, 0.00),
        (0.5, +4.0, 0.022, 0.22),
    ]
    out = _mod._fold_2d_symmetric_to_positive(rows_2d)
    assert len(out) == 2  # |δ| ∈ {0, 4}
    out_by_key = {(m, d): (cn, cm) for (m, d, cn, cm) in out}
    assert (0.5, 0.0) in out_by_key
    assert (0.5, 4.0) in out_by_key
    cn, cm = out_by_key[(0.5, 4.0)]
    assert cn == pytest.approx((0.020 + 0.022) / 2)
    assert cm == pytest.approx((0.18 + 0.22) / 2)
    # No negative δ rows leak through.
    assert all(d >= 0 for (_m, d, _cn, _cm) in out)


# ── end-to-end convert_csv on a synthetic test fixture ─────────────
def test_convert_csv_canonical_passthrough(tmp_path: Path) -> None:
    """Already-canonical 2-D file with only +δ rows → method=passthrough_2d."""
    src = tmp_path / "fin.csv"
    src.write_text(
        "Mach,delta_deg,Cnd,Cmd\n"
        "0.5,0.0,0.0,0.0\n"
        "0.5,2.0,0.01,0.10\n"
        "1.0,0.0,0.0,0.0\n"
        "1.0,2.0,0.02,0.20\n",
        encoding="utf-8",
    )
    rows, method = _mod.convert_csv(src)
    assert method == "passthrough_2d"
    assert len(rows) == 4


def test_convert_csv_3d_classifies_correctly(tmp_path: Path) -> None:
    """3-D source with 2 alphas × 2 deltas × 2 machs = 8 rows → 4 rows out."""
    src = tmp_path / "fin.csv"
    src.write_text(
        "Mach,alpha_deg,delta_deg,CNd,CMd\n"
        "0.5,0.0,0.0,0.0,0.0\n"
        "0.5,2.0,0.0,0.0,0.0\n"
        "0.5,0.0,4.0,0.10,0.30\n"
        "0.5,2.0,4.0,0.12,0.34\n"
        "1.0,0.0,0.0,0.0,0.0\n"
        "1.0,2.0,0.0,0.0,0.0\n"
        "1.0,0.0,4.0,0.20,0.40\n"
        "1.0,2.0,4.0,0.22,0.44\n",
        encoding="utf-8",
    )
    rows, method = _mod.convert_csv(src)
    assert method == "alpha_mean_over_3d"
    assert len(rows) == 4  # 2 Mach × 2 delta


def test_convert_csv_missing_file_fails_loud(tmp_path: Path) -> None:
    src = tmp_path / "absent.csv"
    with pytest.raises(FileNotFoundError):
        _mod.convert_csv(src)


# ── output format passes the strict 2-D parser ─────────────────────
def test_formatted_csv_matches_canonical_header(tmp_path: Path) -> None:
    """The header line of the emitted file MUST equal the parser's check."""
    rows = [
        (0.5, 0.0, 0.0, 0.0),
        (0.5, 4.0, 0.01, 0.10),
        (1.0, 0.0, 0.0, 0.0),
        (1.0, 4.0, 0.02, 0.20),
    ]
    text = _mod._format_canonical_csv(
        rocket_id="test_rocket",
        source_basename="fin.csv",
        method_tag="alpha_mean_over_3d",
        rows=rows,
    )
    # Strip provenance comments → find the header row.
    data_lines = [
        ln for ln in text.splitlines()
        if ln.strip() and not ln.lstrip().startswith("#")
    ]
    assert data_lines[0] == "Mach,delta_deg,Cnd,Cmd"
    assert len(data_lines) == 5  # header + 4 rows


def test_formatted_csv_parses_via_presets_loader() -> None:
    """Round-trip: adapter output → ``_load_fin_deflection_coeffs_csv`` parser
    must succeed (the production loader the design tool uses).
    """
    pytest.importorskip("yaml")  # the loader sometimes pulls yaml indirectly
    sys.path.insert(0, str(_REPO_ROOT / "py_glue"))
    from m13_py.server.presets import _load_fin_deflection_coeffs_csv  # noqa: E402

    rows = [
        (0.5, 0.0, 0.0, 0.0),
        (0.5, 4.0, 0.01, 0.10),
        (1.0, 0.0, 0.0, 0.0),
        (1.0, 4.0, 0.02, 0.20),
    ]
    text = _mod._format_canonical_csv("test_rocket", "fin.csv",
                                      "alpha_mean_over_3d", rows)
    import tempfile

    with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False) as tmp:
        tmp.write(text)
        tmp_path = Path(tmp.name)
    try:
        grid = _load_fin_deflection_coeffs_csv(tmp_path)
        assert grid.mach_axis == [0.5, 1.0]
        assert grid.delta_axis_deg == [0.0, 4.0]
    finally:
        tmp_path.unlink(missing_ok=True)
