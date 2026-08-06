from __future__ import annotations

from tools import check_launcher_test_coverage as gate


def _matrix() -> dict:
    return {
        "archetypes": {
            archetype: {
                "test_file": "core_cpp/tests/test_launcher.cpp",
                "cells": {
                    category: {
                        "status": "n_a",
                        "reason": "synthetic contract fixture",
                    }
                    for category in gate.CATEGORIES
                },
            }
            for archetype in gate.EXPECTED_ARCHETYPES
        }
    }


def test_negative_missing_required_cell_is_rejected() -> None:
    matrix = _matrix()
    matrix["archetypes"]["rail"]["cells"].pop("smoke")
    violations = gate._validate_cells(matrix)
    assert any(v.kind == "missing_cell" for v in violations)


def test_positive_complete_matrix_schema_passes() -> None:
    matrix = _matrix()
    assert gate._validate_archetypes(matrix) == []
    assert gate._validate_cells(matrix) == []


def test_edge_unknown_category_is_rejected() -> None:
    matrix = _matrix()
    matrix["archetypes"]["rail"]["cells"]["typo"] = {
        "status": "n_a",
        "reason": "invalid extra category",
    }
    violations = gate._validate_cells(matrix)
    assert any(v.kind == "unknown_category" for v in violations)


def test_smoke_live_repository_matrix_passes() -> None:
    assert gate.main(["--matrix", str(gate.MATRIX_PATH)]) == 0


def test_edge_malformed_test_claim_is_not_parsed() -> None:
    assert gate._parse_claim("TEST(missing-comma)") is None
