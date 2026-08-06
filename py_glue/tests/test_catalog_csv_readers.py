from pathlib import Path

import pytest

from m13_py.server.vehicles import (
    _catalog_rocket_draft_seed,
    _read_catalog_thrust_points,
)


ROOT = Path(__file__).resolve().parents[2]
AGM88_CURVE = (
    ROOT
    / "web"
    / "public"
    / "data"
    / "rocket_models"
    / "agm88_lite"
    / "thrust_curve.csv"
)


def test_agm88_leading_comments_do_not_hide_thrust_header() -> None:
    points = _read_catalog_thrust_points(AGM88_CURVE)

    assert len(points) == 4
    assert points[0] == pytest.approx((0.0, 34856.512, 15.125))


def test_catalog_fork_seed_keeps_agm88_propulsion() -> None:
    draft = _catalog_rocket_draft_seed("agm88_lite", "AGM-88 HARM (lite)")

    assert draft.stages
    assert draft.stages[0].propulsion is not None
    assert draft.stages[0].propulsion.thrust_curve_ref == (
        "agm88_lite/thrust_curve.csv"
    )
