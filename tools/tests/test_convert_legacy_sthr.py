from __future__ import annotations

import csv
import io
from pathlib import Path

import pytest

from tools.convert_legacy_sthr import (
    LEGACY_GRAVITY_M_S2,
    load_legacy_sthr,
    render_catalog_csv,
)


def test_legacy_metadata_and_mass_law_are_preserved(tmp_path: Path) -> None:
    source = tmp_path / "STHR.dat"
    source.write_text("0 0\n0.5 100\n1 50\n1.05 40\n0 10\n", encoding="utf-8")
    table = load_legacy_sthr(source)
    assert table.burn_time_s == 1.05
    assert table.total_impulse_kgf_s == 10.0
    rows = list(csv.DictReader(io.StringIO(render_catalog_csv(table, 4.0).decode())))
    assert [float(row["time_s"]) for row in rows] == [0.0, 0.5, 1.0, 1.05]
    assert float(rows[1]["mass_flow_kg_s"]) == pytest.approx(
        100.0 * 4.0 / (10.0 * LEGACY_GRAVITY_M_S2), abs=1e-16
    )


def test_bad_metadata_fails_loud(tmp_path: Path) -> None:
    source = tmp_path / "bad.dat"
    source.write_text("0 0\n1 1\n2 1\n3 10\n", encoding="utf-8")
    with pytest.raises(ValueError, match="final metadata row"):
        load_legacy_sthr(source)
