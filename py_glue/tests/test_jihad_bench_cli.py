"""P0.2 — jihad-bench CLI wrapper is functional + discoverable.

Eight properties enforced:

  1. ``list`` subcommand prints every registered suite name.
  2. ``run --test <unknown>`` exits with code 2.
  3. ``run --test diagnostic`` passes against real test files.
  4. ``run --test source-category`` passes against real test files.
  5. ``--help`` exits 0.
  6. ``run`` without ``--test`` or ``--all`` exits 2.
  7. Every pattern in the SUITES registry resolves to ≥ 1 file.
  8. The script has a shebang and is importable.

@req SR-CLI-BENCH-001
"""
from __future__ import annotations

import importlib.util
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOL = REPO_ROOT / "tools" / "jihad_bench_cli.py"


def _load_tool_module():
    module_name = "jihad_bench_cli_under_test"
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
# 1. list shows all suites
# ---------------------------------------------------------------------------
def test_list_shows_all_suites() -> None:
    result = _run_cli("list")
    assert result.returncode == 0, result.stderr
    for name in tool.SUITES:
        assert name in result.stdout, f"suite '{name}' missing from list output"


# ---------------------------------------------------------------------------
# 2. run --test with unknown suite exits 2
# ---------------------------------------------------------------------------
def test_run_unknown_suite_exits_nonzero() -> None:
    result = _run_cli("run", "--test", "unknown_xyz")
    assert result.returncode == 2
    assert "unknown suite" in result.stderr.lower()


# ---------------------------------------------------------------------------
# 3. run --test diagnostic passes
# ---------------------------------------------------------------------------
def test_run_diagnostic_suite_exits_zero() -> None:
    result = _run_cli("run", "--test", "diagnostic")
    assert result.returncode == 0, (
        f"diagnostic suite failed:\nstdout:\n{result.stdout[-2000:]}\n"
        f"stderr:\n{result.stderr[-2000:]}"
    )


# ---------------------------------------------------------------------------
# 4. run --test source-category passes
# ---------------------------------------------------------------------------
def test_run_source_category_exits_zero() -> None:
    result = _run_cli("run", "--test", "source-category")
    assert result.returncode == 0, (
        f"source-category suite failed:\nstdout:\n{result.stdout[-2000:]}\n"
        f"stderr:\n{result.stderr[-2000:]}"
    )


# ---------------------------------------------------------------------------
# 5. --help exits 0
# ---------------------------------------------------------------------------
def test_cli_help_exits_zero() -> None:
    result = _run_cli("--help")
    assert result.returncode == 0
    assert "jihad-bench" in result.stdout


# ---------------------------------------------------------------------------
# 6. run without --test or --all exits 2
# ---------------------------------------------------------------------------
def test_run_requires_test_or_all() -> None:
    result = _run_cli("run")
    assert result.returncode == 2


# ---------------------------------------------------------------------------
# 7. every SUITES pattern resolves to ≥ 1 file
# ---------------------------------------------------------------------------
def test_suites_registry_paths_exist() -> None:
    for name, pattern in tool.SUITES.items():
        resolved = tool._resolve_paths(pattern)
        assert len(resolved) >= 1, (
            f"suite '{name}' pattern '{pattern}' resolved to 0 files"
        )


# ---------------------------------------------------------------------------
# 8. script has shebang and is importable
# ---------------------------------------------------------------------------
def test_cli_is_executable() -> None:
    first_line = TOOL.read_text(encoding="utf-8").split("\n", 1)[0]
    assert first_line.startswith("#!"), "missing shebang"
    assert "python" in first_line

    mode = TOOL.stat().st_mode
    assert mode & stat.S_IXUSR, "file is not user-executable"

    assert hasattr(tool, "main"), "main() entry point missing"
    assert hasattr(tool, "SUITES"), "SUITES registry missing"
    assert hasattr(tool, "build_parser"), "build_parser() missing"
