from __future__ import annotations

import csv
import io
from pathlib import Path

import pytest

from tools.convert_legacy_ca_grid import load_legacy_ca_grid, render_catalog_csv


def _grid_text() -> str:
    return """2 2 3
0 2
0.3 0.5
100000 500000 1000000
RE1e5
0.1 0.2
0.3 0.4
RE5e5
0.5 0.6
0.7 0.8
RE1e6
0.9 1.0
1.1 1.2
"""


def test_legacy_grid_is_rendered_with_reynolds_and_even_alpha(tmp_path: Path) -> None:
    source = tmp_path / "CA.dat"
    source.write_text(_grid_text(), encoding="utf-8")
    grid = load_legacy_ca_grid(source)
    rows = list(csv.DictReader(io.StringIO(render_catalog_csv(grid).decode())))
    assert len(rows) == 2 * 3 * 3
    assert rows[0] == {
        "Mach": "0.3", "alpha_deg": "-2", "Reynolds": "100000", "CA": "0.3"
    }
    positive = next(
        row for row in rows
        if row["Mach"] == "0.3" and row["alpha_deg"] == "2"
        and row["Reynolds"] == "100000"
    )
    assert positive["CA"] == "0.3"


def test_active_re_count_preserves_legacy_runtime_subset(tmp_path: Path) -> None:
    source = tmp_path / "CA.dat"
    source.write_text(_grid_text(), encoding="utf-8")
    rows = list(csv.DictReader(io.StringIO(
        render_catalog_csv(load_legacy_ca_grid(source), active_re_count=2).decode()
    )))
    assert {float(row["Reynolds"]) for row in rows} == {100000.0, 500000.0}


def test_malformed_dimension_fails_loud(tmp_path: Path) -> None:
    source = tmp_path / "bad.dat"
    malformed = _grid_text().replace("2 2 3", "2 2 4", 1).replace(
        "100000 500000 1000000", "100000 500000 1000000 2000000", 1
    )
    source.write_text(malformed, encoding="utf-8")
    with pytest.raises(ValueError, match="declares 4 Reynolds stations"):
        load_legacy_ca_grid(source)

    recovered = load_legacy_ca_grid(source, active_re_count=3)
    assert recovered.reynolds == (100000.0, 500000.0, 1000000.0)
