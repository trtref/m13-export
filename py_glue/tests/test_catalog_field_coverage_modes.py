"""Mode-aware catalog direct-run coverage regression tests.

The classical separated stack and the merged ``fused_reserve`` stack own
different configuration blocks.  These tests keep the registry predicate
generic while proving that an explicit fused mode cannot weaken legacy
catalog checks.

@req Rule #13 Rule #20 Rule #98 Rule #103
"""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import sys

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

from m13_py.server import catalog_field_coverage  # noqa: E402


def _raw(rocket_id: str) -> dict:
    path = (
        ROOT
        / "web"
        / "public"
        / "data"
        / "rocket_models"
        / rocket_id
        / "rocket_properties.yaml"
    )
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    return payload


def test_m397_fused_reserve_uses_native_contract() -> None:
    raw = _raw("rocket_canard_warhead_mex397")

    assert catalog_field_coverage.catalog_reference_direct_run_gaps(raw) == []


@pytest.mark.parametrize(
    ("missing_block", "expected_gap"),
    [
        ("frg_gain_schedule", "missing-catalog-input: frg_gain_schedule"),
        ("frg_guidance", "missing-catalog-input: frg_guidance"),
    ],
)
def test_fused_reserve_missing_native_block_fails_precisely(
    missing_block: str,
    expected_gap: str,
) -> None:
    raw = _raw("rocket_canard_warhead_mex397")
    raw.pop(missing_block)

    assert catalog_field_coverage.catalog_reference_direct_run_gaps(raw) == [
        expected_gap
    ]


def test_classical_catalog_contract_remains_green() -> None:
    raw = _raw("Qabthah1")

    assert catalog_field_coverage.catalog_reference_direct_run_gaps(raw) == []


@pytest.mark.parametrize("mode", [None, "separated", "unknown-mode"])
def test_missing_or_non_fused_mode_keeps_classical_checks_fail_closed(
    mode: str | None,
) -> None:
    raw = deepcopy(_raw("rocket_canard_warhead_mex397"))
    recommended = raw["recommended_gnc"]
    if mode is None:
        recommended.pop("gnc_mode", None)
    else:
        recommended["gnc_mode"] = mode

    gaps = catalog_field_coverage.catalog_reference_direct_run_gaps(raw)

    assert {
        "missing-catalog-input: recommended_gnc.control",
        "missing-catalog-input: recommended_gnc.allocation",
        "missing-catalog-input: recommended_gnc.guidance.program",
        "missing-catalog-input: recommended_gnc.control_gain_table|control_tuning",
    }.issubset(gaps)
    assert "missing-catalog-input: frg_gain_schedule" not in gaps
    assert "missing-catalog-input: frg_guidance" not in gaps


def test_malformed_runtime_predicate_fails_loud(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        catalog_field_coverage,
        "_registry_entries",
        lambda: [
            {
                "id": "bad-predicate",
                "required_for": ["catalog-reference-direct-run"],
                "applies_when": {
                    "path": "rocket_properties.recommended_gnc.gnc_mode",
                    "operator": "contains",
                    "value": "fused_reserve",
                },
                "catalog_paths": ["rocket_properties.frg_guidance"],
                "missing_policy": "missing-catalog-input",
                "completion_gap": "unreachable",
            }
        ],
    )

    with pytest.raises(ValueError, match="applies_when.operator"):
        catalog_field_coverage.catalog_reference_direct_run_gaps({})
