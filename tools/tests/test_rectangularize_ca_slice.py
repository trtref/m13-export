from __future__ import annotations

import csv
import io
from pathlib import Path

import pytest

from tools.rectangularize_ca_slice import SliceGridError, generate_text


SLICE = """Mach,alpha_deg,Reynolds,CA
0.3,0,1000,0.30
0.3,4,1000,0.34
0.8,0,2000,0.40
0.8,4,2000,0.44
"""


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def _data_rows(text: str) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(text)))


def test_expands_linked_slice_to_full_three_dimensional_grid(tmp_path: Path) -> None:
    text = generate_text(_write(tmp_path / "slice.csv", SLICE))
    rows = _data_rows(text)
    assert len(rows) == 8
    assert {float(row["Reynolds"]) for row in rows} == {1000.0, 2000.0}
    assert {
        float(row["CA"])
        for row in rows
        if float(row["Mach"]) == 0.3 and float(row["alpha_deg"]) == 4.0
    } == {0.34}


def test_values_from_2d_supplies_powered_ca_on_identical_axes(tmp_path: Path) -> None:
    source = _write(tmp_path / "slice.csv", SLICE)
    base = _write(
        tmp_path / "aero.csv",
        "Mach,alpha_deg,Cd,Cn,Cm\n"
        "0.3,0,0.10,0,0\n0.3,4,0.14,0,0\n"
        "0.8,0,0.20,0,0\n0.8,4,0.24,0,0\n",
    )
    rows = _data_rows(generate_text(source, base))
    assert {
        float(row["CA"])
        for row in rows
        if float(row["Mach"]) == 0.8 and float(row["alpha_deg"]) == 4.0
    } == {0.24}


def test_generation_is_byte_deterministic(tmp_path: Path) -> None:
    source = _write(tmp_path / "slice.csv", SLICE)
    assert generate_text(source) == generate_text(source)


def test_rejects_multiple_reynolds_anchors_for_one_mach(tmp_path: Path) -> None:
    bad = SLICE.replace("0.3,4,1000", "0.3,4,1500")
    with pytest.raises(SliceGridError, match="multiple Reynolds anchors"):
        generate_text(_write(tmp_path / "bad.csv", bad))


def test_rejects_mismatched_two_dimensional_axes(tmp_path: Path) -> None:
    source = _write(tmp_path / "slice.csv", SLICE)
    base = _write(
        tmp_path / "aero.csv",
        "Mach,alpha_deg,CA,CN,CM\n"
        "0.3,0,0.10,0,0\n0.3,4,0.14,0,0\n"
        "0.9,0,0.20,0,0\n0.9,4,0.24,0,0\n",
    )
    with pytest.raises(SliceGridError, match="axes do not match"):
        generate_text(source, base)

