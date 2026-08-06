"""Rule #59 tests for the Rule #24 registry-dispatch gate."""

from __future__ import annotations

import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import check_registry_dispatch as gate  # noqa: E402


def _write_source(root: Path, text: str, filename: str = "factory.py") -> Path:
    path = root / "py_glue" / "m13_py" / "server" / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_detects_string_elif_cascade(tmp_path: Path) -> None:
    path = _write_source(
        tmp_path,
        "def build(kind):\n"
        "    if kind == 'a': return 1\n"
        "    elif kind == 'b': return 2\n"
        "    elif kind == 'c': return 3\n"
        "    elif kind == 'd': return 4\n",
    )
    hits = gate._scan_file(path, threshold=4)
    assert len(hits) == 1
    assert hits[0].chain_length == 4
    assert hits[0].var_name == "kind"


def test_detects_consecutive_string_dispatch_ifs(tmp_path: Path) -> None:
    path = _write_source(
        tmp_path,
        "def build(name):\n"
        "    if name == 'a': return 1\n"
        "    if name == 'b': return 2\n"
        "    if name == 'c': return 3\n"
        "    if name == 'd': return 4\n",
    )
    hits = gate._scan_file(path, threshold=4)
    assert any(hit.chain_length == 4 and hit.var_name == "name" for hit in hits)


def test_string_membership_branch_cannot_split_a_cascade(tmp_path: Path) -> None:
    path = _write_source(
        tmp_path,
        "def build(kind):\n"
        "    if kind == 'a': return 1\n"
        "    elif kind == 'b': return 2\n"
        "    elif kind in ('c', 'd'): return 3\n"
        "    elif kind == 'e': return 4\n",
    )
    hits = gate._scan_file(path, threshold=4)
    assert len(hits) == 1
    assert hits[0].chain_length == 4
    assert hits[0].var_name == "kind"


def test_detects_reversed_string_equality(tmp_path: Path) -> None:
    path = _write_source(
        tmp_path,
        "def build(kind):\n"
        "    if 'a' == kind: return 1\n"
        "    elif 'b' == kind: return 2\n"
        "    elif 'c' == kind: return 3\n"
        "    elif 'd' == kind: return 4\n",
    )
    hits = gate._scan_file(path, threshold=4)
    assert len(hits) == 1
    assert hits[0].var_name == "kind"


def test_numeric_branching_is_not_registry_dispatch(tmp_path: Path) -> None:
    path = _write_source(
        tmp_path,
        "def classify(value):\n"
        "    if value == 1: return 'a'\n"
        "    elif value == 2: return 'b'\n"
        "    elif value == 3: return 'c'\n"
        "    elif value == 4: return 'd'\n",
    )
    assert gate._scan_file(path, threshold=4) == []


def test_explicit_state_machine_allow_list_is_honored(tmp_path: Path) -> None:
    path = _write_source(
        tmp_path,
        "def transition(kind):\n"
        "    if kind == 'a': return 1\n"
        "    elif kind == 'b': return 2\n"
        "    elif kind == 'c': return 3\n"
        "    elif kind == 'd': return 4\n",
        filename="flight_state.py",
    )
    assert gate._scan_file(path, threshold=4) == []


def test_allow_list_is_path_scoped_not_name_scoped(tmp_path: Path) -> None:
    path = _write_source(
        tmp_path,
        "def transition(kind):\n"
        "    if kind == 'a': return 1\n"
        "    elif kind == 'b': return 2\n"
        "    elif kind == 'c': return 3\n"
        "    elif kind == 'd': return 4\n",
        filename="unrelated_factory.py",
    )
    hits = gate._scan_file(path, threshold=4)
    assert len(hits) == 1
    assert hits[0].function == "transition"


def test_malformed_python_is_skipped_without_false_claim(tmp_path: Path) -> None:
    path = _write_source(tmp_path, "def broken(:\n")
    assert gate._scan_file(path, threshold=4) == []


def test_cli_check_blocks_and_report_mode_is_advisory(tmp_path: Path) -> None:
    _write_source(
        tmp_path,
        "def build(kind):\n"
        "    if kind == 'a': return 1\n"
        "    elif kind == 'b': return 2\n"
        "    elif kind == 'c': return 3\n"
        "    elif kind == 'd': return 4\n",
    )
    assert gate.main(["--repo-root", str(tmp_path)]) == 1
    assert gate.main(["--repo-root", str(tmp_path), "--report"]) == 0


def test_live_repository_gate_runs_without_tooling_error() -> None:
    assert gate.main(["--repo-root", str(ROOT)]) in {0, 1}
