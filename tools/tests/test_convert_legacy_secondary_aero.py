from __future__ import annotations

import csv
import io

from tools.convert_legacy_secondary_aero import render_fin_coeffs, render_fin_drag


def _section(scale: float) -> tuple[tuple[float, ...], ...]:
    return tuple(
        tuple(scale * (row + col) for col in range(10)) for row in range(7)
    )


def test_fin_drag_is_per_fin_increment_from_zero_deflection() -> None:
    rows = list(csv.DictReader(io.StringIO(
        render_fin_drag({"CAD": _section(0.4)}).decode()
    )))
    assert float(rows[0]["Cd_delta"]) == 0.0
    delta_2 = next(
        row for row in rows if row["Mach"] == "0.3" and row["delta_deg"] == "2"
    )
    assert float(delta_2["Cd_delta"]) == 0.1


def test_hinge_section_is_preserved_with_odd_symmetry() -> None:
    rows = list(csv.DictReader(io.StringIO(render_fin_coeffs({
        "CND": _section(1.0),
        "CMD": _section(-1.0),
        "CH-DEF": _section(-0.1),
    }).decode())))
    positive = next(
        row for row in rows if row["Mach"] == "0.3" and row["delta_deg"] == "2"
    )
    negative = next(
        row for row in rows if row["Mach"] == "0.3" and row["delta_deg"] == "-2"
    )
    assert float(positive["CH_d"]) == -0.1
    assert float(negative["CH_d"]) == 0.1
