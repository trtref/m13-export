"""Catalog stability payload consistency for the Stage-1 UI.

The catalog UI no longer compares a Barrowman draft estimate to a table-derived
classification. It receives one coherent payload: critical-Mach CP, wet/dry
CG, wet/dry margins, and provenance. These tests lock the arithmetic identity
that the browser resolver consumes for every rocket.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
ROCKETS_DIR = ROOT / "web" / "public" / "data" / "rocket_models"


def _catalog_rockets() -> list[tuple[str, dict]]:
    rows: list[tuple[str, dict]] = []
    for yml in sorted(ROCKETS_DIR.glob("*/rocket_properties.yaml")):
        doc = yaml.safe_load(yml.read_text(encoding="utf-8"))
        if isinstance(doc, dict):
            rows.append((yml.parent.name, doc))
    return rows


@pytest.mark.parametrize(
    ("rocket_id", "doc"),
    _catalog_rockets(),
    ids=lambda value: value if isinstance(value, str) else "<catalog>",
)
def test_catalog_payload_closes_cp_cg_margin_identity(rocket_id: str, doc: dict):
    stability = doc["stability"]
    diameter = float(doc["geometry"]["diameter_m"])
    cp = float(stability["x_cp_m_from_nose"])
    cg_full = float(stability["x_cg_full_m_from_nose"])
    cg_dry = float(stability["x_cg_dry_m_from_nose"])
    sm_full = float(stability["static_margin_full_calibers"])
    sm_dry = float(stability["static_margin_dry_calibers"])
    sm_worst = float(stability["static_margin_calibers"])

    assert stability["method"] == "aero_coefficient_slopes", rocket_id
    assert stability["source"] == "catalog_aero", rocket_id
    assert stability["critical_loading"] in {"full", "dry"}, rocket_id
    # The generated payload rounds each exported scalar to 6 decimals, so
    # reconstructing a ratio from the rounded CP/CG can accumulate ~1e-5 cal.
    assert (cp - cg_full) / diameter == pytest.approx(sm_full, abs=1e-5)
    assert (cp - cg_dry) / diameter == pytest.approx(sm_dry, abs=1e-5)
    assert min(sm_full, sm_dry) == pytest.approx(sm_worst, abs=1e-5)


def test_saier_payload_has_one_cp_for_both_loading_states():
    path = (
        ROCKETS_DIR
        / "rocket_canard_single_Sa_r"
        / "rocket_properties.yaml"
    )
    stability = yaml.safe_load(path.read_text(encoding="utf-8"))["stability"]

    assert stability["critical_mach"] == pytest.approx(5.0)
    assert stability["x_cp_m_from_nose"] == pytest.approx(3.335387)
    assert stability["x_cg_full_m_from_nose"] == pytest.approx(3.337)
    assert stability["x_cg_dry_m_from_nose"] == pytest.approx(2.808)
    assert stability["static_margin_full_calibers"] == pytest.approx(-0.004969)
    assert stability["static_margin_dry_calibers"] == pytest.approx(1.625231)
