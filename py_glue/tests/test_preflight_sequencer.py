"""P0.3 — Pre-flight gate sequencer is functional + produces valid reports.

Eight properties enforced:

  1. ``--run --output`` creates the output file.
  2. Output contains the report header.
  3. Output contains every gate name from PREFLIGHT_GATES.
  4. Output contains an aggregate verdict (GO or NO-GO).
  5. Output contains a signature block.
  6. ``--check`` passes on a report produced by ``--run``.
  7. ``--check`` fails on a missing file.
  8. GateResult dataclass has all required fields.

@req SR-PREFLIGHT-SEQ-001
"""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOL = REPO_ROOT / "tools" / "preflight_sequencer.py"


def _load_tool_module():
    module_name = "preflight_sequencer_under_test"
    if module_name in sys.modules:
        return sys.modules[module_name]
    spec = importlib.util.spec_from_file_location(module_name, TOOL)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


tool = _load_tool_module()


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    py_path = str(REPO_ROOT / "py_glue")
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{py_path}:{existing}" if existing else py_path
    return subprocess.run(
        [sys.executable, str(TOOL), *args],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        env=env,
    )


# ---------------------------------------------------------------------------
# 1. --run produces output file
# ---------------------------------------------------------------------------
def test_run_produces_output_file(tmp_path: Path) -> None:
    out = tmp_path / "report.md"
    result = _run_cli("--run", "--output", str(out))
    assert result.returncode == 0, result.stderr
    assert out.exists()
    assert out.stat().st_size > 0


# ---------------------------------------------------------------------------
# 2. Output contains report header
# ---------------------------------------------------------------------------
def test_run_output_contains_header(tmp_path: Path) -> None:
    out = tmp_path / "report.md"
    _run_cli("--run", "--output", str(out))
    content = out.read_text(encoding="utf-8")
    assert "JIHAD Pre-Flight Gate Report" in content


# ---------------------------------------------------------------------------
# 3. Output contains all gate names
# ---------------------------------------------------------------------------
def test_run_output_contains_all_gates(tmp_path: Path) -> None:
    out = tmp_path / "report.md"
    _run_cli("--run", "--output", str(out))
    content = out.read_text(encoding="utf-8")
    for gate in tool.PREFLIGHT_GATES:
        assert gate["name"] in content, f"gate '{gate['name']}' missing from report"


# ---------------------------------------------------------------------------
# 4. Output contains aggregate verdict
# ---------------------------------------------------------------------------
def test_run_output_contains_verdict(tmp_path: Path) -> None:
    out = tmp_path / "report.md"
    _run_cli("--run", "--output", str(out))
    content = out.read_text(encoding="utf-8")
    assert "Aggregate Verdict" in content
    assert "**GO**" in content or "**NO-GO**" in content


# ---------------------------------------------------------------------------
# 5. Output contains signature block
# ---------------------------------------------------------------------------
def test_run_output_contains_signature_block(tmp_path: Path) -> None:
    out = tmp_path / "report.md"
    _run_cli("--run", "--output", str(out))
    content = out.read_text(encoding="utf-8")
    assert "Signature Block" in content
    assert "DAL-A Reviewer" in content
    assert "Flight Authority Board Chair" in content
    assert "Range Safety Officer" in content


# ---------------------------------------------------------------------------
# 6. --check passes on valid report
# ---------------------------------------------------------------------------
def test_check_passes_on_valid_report(tmp_path: Path) -> None:
    out = tmp_path / "report.md"
    run_result = _run_cli("--run", "--output", str(out))
    assert run_result.returncode == 0, run_result.stderr

    check_result = _run_cli("--check", "--output", str(out))
    assert check_result.returncode == 0, check_result.stderr


# ---------------------------------------------------------------------------
# 7. --check fails on missing file
# ---------------------------------------------------------------------------
def test_check_fails_on_missing_file(tmp_path: Path) -> None:
    out = tmp_path / "nonexistent.md"
    result = _run_cli("--check", "--output", str(out))
    assert result.returncode == 1
    assert "missing" in result.stderr.lower()


# ---------------------------------------------------------------------------
# 8. GateResult dataclass has all required fields
# ---------------------------------------------------------------------------
def test_gate_result_dataclass_fields() -> None:
    from dataclasses import fields as dc_fields

    field_names = {f.name for f in dc_fields(tool.GateResult)}
    expected = {"gate_name", "status", "measured_value", "threshold", "timestamp", "notes"}
    assert field_names == expected


# ---------------------------------------------------------------------------
# 9. --run simulated values show margin (measured < threshold)
# ---------------------------------------------------------------------------
def test_run_simulated_values_show_margin(tmp_path: Path) -> None:
    out = tmp_path / "report.md"
    _run_cli("--run", "--output", str(out))
    content = out.read_text(encoding="utf-8")
    for gate in tool.PREFLIGHT_GATES:
        expected_measured = round(gate["threshold"] * 0.8, 4)
        assert str(expected_measured) in content, (
            f"expected measured value {expected_measured} for gate '{gate['name']}'"
        )


# ---------------------------------------------------------------------------
# 10. --check fails on truncated report
# ---------------------------------------------------------------------------
def test_check_fails_on_truncated_report(tmp_path: Path) -> None:
    out = tmp_path / "report.md"
    out.write_text("# JIHAD Pre-Flight Gate Report\n\ntruncated\n", encoding="utf-8")
    result = _run_cli("--check", "--output", str(out))
    assert result.returncode == 1
    assert "invalid" in result.stderr.lower() or "missing" in result.stderr.lower()


# ---------------------------------------------------------------------------
# 11. Script has shebang and is executable
# ---------------------------------------------------------------------------
def test_cli_is_executable() -> None:
    import stat

    first_line = TOOL.read_text(encoding="utf-8").split("\n", 1)[0]
    assert first_line.startswith("#!"), "missing shebang"
    assert "python" in first_line

    mode = TOOL.stat().st_mode
    assert mode & stat.S_IXUSR, "file is not user-executable"

    assert hasattr(tool, "main"), "main() entry point missing"
    assert hasattr(tool, "build_parser"), "build_parser() missing"
    assert hasattr(tool, "PREFLIGHT_GATES"), "PREFLIGHT_GATES registry missing"
