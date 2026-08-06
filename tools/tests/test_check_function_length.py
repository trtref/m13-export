from __future__ import annotations

from pathlib import Path

from tools import check_function_length as gate


def _write_python(root: Path, source: str) -> Path:
    path = root / "tools" / "sample.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return path


def _long_function(*, waiver: bool = False) -> str:
    marker = "  # allow-long-function: reviewed legacy" if waiver else ""
    body = "\n".join("    value += 1" for _ in range(252))
    return f"def oversized():{marker}\n    value = 0\n{body}\n    return value\n"


def test_negative_oversized_python_function_is_rejected(tmp_path: Path) -> None:
    violations = gate._scan_python(
        _write_python(tmp_path, _long_function()),
        tmp_path,
    )
    assert len(violations) == 1
    assert violations[0].func_name == "oversized"


def test_positive_short_python_function_passes(tmp_path: Path) -> None:
    path = _write_python(tmp_path, "def compact():\n    return 1\n")
    assert gate._scan_python(path, tmp_path) == []


def test_exemption_inline_waiver_is_honored(tmp_path: Path) -> None:
    path = _write_python(tmp_path, _long_function(waiver=True))
    assert gate._scan_python(path, tmp_path) == []


def test_edge_malformed_python_does_not_create_false_claim(tmp_path: Path) -> None:
    path = _write_python(tmp_path, "def broken(:\n")
    assert gate._scan_python(path, tmp_path) == []


def test_smoke_live_gate_source_scans_without_tooling_error() -> None:
    path = gate.Path(gate.__file__).resolve()
    violations = gate._scan_python(path, path.parents[1])
    assert isinstance(violations, list)
