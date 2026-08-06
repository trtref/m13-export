"""Cross-layer contract for the high-Mach correction default.

The server owns the fallback, catalogs author an explicit value, and the UI
consumes a generated mirror. Explicit ``False`` is never replaced by the
fallback.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml
from fastapi import HTTPException


ROOT = Path(__file__).resolve().parents[2]
PY_GLUE = ROOT / "py_glue"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(PY_GLUE) not in sys.path:
    sys.path.insert(0, str(PY_GLUE))

from m13_py.server.catalog_scenarios import _catalog_aerodynamics
from m13_py.server.high_mach_policy import (
    DEFAULT_ENABLE_HIGH_MACH_CORRECTIONS,
)
from m13_py.server.reference_trajectory import ReferenceCaseInputs
from m13_py.server.schemas import RunRequest
from m13_py.server.vehicles import AerodynamicsSpec
from tools import generate_high_mach_policy


CATALOG_ROOT = ROOT / "web/public/data/rocket_models"


def test_server_and_generated_ui_share_one_default() -> None:
    assert DEFAULT_ENABLE_HIGH_MACH_CORRECTIONS is True
    assert (
        RunRequest.model_fields["enable_high_mach_corrections"].default
        is DEFAULT_ENABLE_HIGH_MACH_CORRECTIONS
    )
    assert (
        AerodynamicsSpec.model_fields["enable_high_mach_corrections"].default
        is DEFAULT_ENABLE_HIGH_MACH_CORRECTIONS
    )
    assert (
        ReferenceCaseInputs.model_fields["enable_high_mach_corrections"].default
        is DEFAULT_ENABLE_HIGH_MACH_CORRECTIONS
    )
    assert generate_high_mach_policy.TS_POLICY.read_text(encoding="utf-8") == (
        generate_high_mach_policy.expected_typescript()
    )


def test_every_root_catalog_authors_an_explicit_boolean() -> None:
    catalogs = sorted(CATALOG_ROOT.glob("*/rocket_properties.yaml"))
    assert catalogs
    values: dict[str, bool] = {}
    for path in catalogs:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        aero = raw.get("aero") if isinstance(raw, dict) else None
        assert isinstance(aero, dict), f"{path}: missing aero mapping"
        value = aero.get("enable_high_mach_corrections")
        assert isinstance(value, bool), (
            f"{path}: enable_high_mach_corrections must be explicit boolean"
        )
        values[path.parent.name] = value

    assert values["Qabthah1"] is True
    # Preserve a real catalog opt-out; the unified default must not overwrite
    # an explicitly authored False value.
    assert values["rocket_canard_warhead_raj"] is False


def test_catalog_projection_preserves_false_and_rejects_missing() -> None:
    projected = _catalog_aerodynamics(
        {
            "meta": {},
            "geometry": {"diameter_m": 0.127},
            "aero": {"enable_high_mach_corrections": False},
        }
    )
    assert projected["enableHighMachCorrections"] is False

    with pytest.raises(HTTPException) as exc_info:
        _catalog_aerodynamics(
            {
                "meta": {},
                "geometry": {"diameter_m": 0.127},
                "aero": {},
            }
        )
    assert exc_info.value.status_code == 422
    assert exc_info.value.detail["reason"] == "catalog_high_mach_policy_missing"

