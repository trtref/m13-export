"""Regression contract for iskander_lite's stage-specific propulsion data."""

from __future__ import annotations

import csv
from pathlib import Path

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[2]
CATALOG = ROOT / "web/public/data/rocket_models/iskander_lite"
CATALOG_YAML = CATALOG / "rocket_properties.yaml"
STANDARD_GRAVITY_M_S2 = 9.80665


def _integral(points: list[tuple[float, float]]) -> float:
    return sum(
        0.5 * (left[1] + right[1]) * (right[0] - left[0])
        for left, right in zip(points, points[1:])
    )


def _read_curve(path: Path) -> list[dict[str, float]]:
    with path.open(newline="", encoding="utf-8") as stream:
        rows = [
            row
            for row in csv.DictReader(
                line for line in stream if not line.startswith("#")
            )
        ]
    return [
        {
            "time": float(row["t_s"]),
            "thrust": float(row["thrust_n"]),
            "mdot": float(row["mdot_kg_s"]),
        }
        for row in rows
    ]


@pytest.mark.parametrize("stage_id", ["booster", "warhead"])
def test_each_stage_curve_matches_its_own_mass_duration_and_isp(
    stage_id: str,
) -> None:
    catalog = yaml.safe_load(CATALOG_YAML.read_text(encoding="utf-8"))
    stage = next(item for item in catalog["stages"] if item["stage_id"] == stage_id)
    solid = stage["solid"]
    curve_path = CATALOG / solid["thrust_curve_csv"]
    rows = _read_curve(curve_path)

    # The path itself must identify the same stage; this catches accidentally
    # copying/referencing the booster curve as the warhead curve.
    assert curve_path.parent.name == stage_id
    assert rows[0]["time"] == 0.0
    assert rows[-1]["time"] == pytest.approx(
        float(solid["burn_time_s"]), abs=0.0, rel=0.0
    )
    assert rows[-1]["thrust"] == 0.0
    assert rows[-1]["mdot"] == 0.0

    burned_mass = _integral([(row["time"], row["mdot"]) for row in rows])
    assert burned_mass == pytest.approx(
        float(stage["mass"]["mass_propellant_kg"]), abs=1e-9, rel=0.0
    )

    expected_ratio = float(solid["isp_vacuum_s"]) * STANDARD_GRAVITY_M_S2
    for row in rows:
        if row["mdot"] > 0.0:
            assert row["thrust"] / row["mdot"] == pytest.approx(
                expected_ratio, abs=1e-9, rel=1e-12
            )


def test_booster_and_warhead_do_not_share_one_curve() -> None:
    booster = (CATALOG / "stages/booster/thrust_curve.csv").read_bytes()
    warhead = (CATALOG / "stages/warhead/thrust_curve.csv").read_bytes()
    assert booster != warhead
