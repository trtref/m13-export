from __future__ import annotations

import importlib.util
import math
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "tools/run_frg_longitudinal_isolation_matrix.py"
SPEC = importlib.util.spec_from_file_location("frg_longitudinal_matrix", MODULE_PATH)
assert SPEC is not None and SPEC.loader is not None
matrix = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(matrix)


def test_path_metrics_reports_first_limit_and_rmse() -> None:
    oracle = [[0.0, 10.0, 20.0, 30.0], [1.0, 11.0, 21.0, 31.0]]
    candidate = [[0.0, 10.0, 20.0, 30.0], [1.0, 211.0, 21.0, 41.0]]

    result = matrix._path_metrics(candidate, oracle)

    assert result["overall_pass"] is False
    assert result["fields"]["downrange_m"]["first_limit_exceedance"]["index"] == 1
    assert math.isclose(result["fields"]["downrange_m"]["rmse"], math.sqrt(20000.0))
    assert result["fields"]["altitude_m"]["passed"] is True
    assert result["fields"]["speed_m_s"]["passed"] is False


def test_replace_once_rejects_ambiguous_source_anchor() -> None:
    try:
        matrix._replace_once("x x", "x", "y", "anchor")
    except matrix.MatrixDiagnosticError as exc:
        assert "expected one source anchor" in str(exc)
    else:
        raise AssertionError("ambiguous patch anchor must fail loud")


def test_angle_error_wraps_at_180_degrees() -> None:
    assert math.isclose(matrix._angle_error_deg(359.0, 1.0), -2.0)
    assert math.isclose(matrix._angle_error_deg(1.0, 359.0), 2.0)
