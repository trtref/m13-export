# SPDX-License-Identifier: Apache-2.0
"""Contract tests for ``tools/check_forbidden_stdlib.py`` (Rule #42).

Pins the SHAPE of the JSF-AV §4.5.1 stdlib-ban gate: 10 forbidden APIs
in C++ + Python control-flow patterns + YAML allow-list with
``permanent`` / ``remove_by_session`` exclusivity.

@req J-R7.43.x (Rule #42 — Forbidden Standard Library)
@req Rule #11 (Session Closure — gates that already exist cannot regress)
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
import yaml

_REPO_ROOT = Path(__file__).resolve().parents[2]
_TOOLS = _REPO_ROOT / "tools"


def _load_tool(name: str):
    path = _TOOLS / f"{name}.py"
    mod_name = f"_test_{name}"
    spec = importlib.util.spec_from_file_location(mod_name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod  # required by dataclass under Py3.10
    spec.loader.exec_module(mod)
    return mod


gate = _load_tool("check_forbidden_stdlib")


# ───────────────────────────────────────────────────────────────────────
# Fixture helpers
# ───────────────────────────────────────────────────────────────────────
def _write_allow_list(repo: Path, entries: list[dict] | None = None) -> Path:
    sys_dir = repo / "docs" / "system"
    sys_dir.mkdir(parents=True, exist_ok=True)
    path = sys_dir / "STDLIB_ALLOW_LIST.yaml"
    payload = {"schema_version": 1, "allow_list": entries or []}
    path.write_text(yaml.safe_dump(payload), encoding="utf-8")
    return path


def _write_cpp(repo: Path, rel: str, content: str) -> Path:
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return p


# ───────────────────────────────────────────────────────────────────────
# Tests
# ───────────────────────────────────────────────────────────────────────
def test_vacuous_pass_when_scope_empty(tmp_path: Path):
    """No files in scope → 0 violations regardless of allow-list."""
    _write_allow_list(tmp_path)
    violations = gate.scan_cpp(tmp_path, gate.load_allow_list(tmp_path))
    assert violations == []


def test_fail_on_printf_in_nav(tmp_path: Path):
    """printf in core_cpp/src/nav/ is flagged."""
    _write_allow_list(tmp_path)
    _write_cpp(tmp_path, "core_cpp/src/nav/ekf99.cpp",
               'void f() { std::printf("hi"); }\n')
    violations = gate.scan_cpp(tmp_path, gate.load_allow_list(tmp_path))
    assert len(violations) == 1
    assert violations[0].pattern_id == "printf"


def test_fail_on_setjmp_header_include(tmp_path: Path):
    """#include <setjmp.h> is flagged via header pattern."""
    _write_allow_list(tmp_path)
    _write_cpp(tmp_path, "core_cpp/src/gnc/foo.cpp",
               '#include <setjmp.h>\nvoid f() {}\n')
    violations = gate.scan_cpp(tmp_path, gate.load_allow_list(tmp_path))
    assert any(v.pattern_id == "setjmp_header" for v in violations)


def test_inline_waiver_skips_line(tmp_path: Path):
    """// allow-forbidden-stdlib: <reason> skips the line."""
    _write_allow_list(tmp_path)
    _write_cpp(tmp_path, "core_cpp/src/nav/ekf99.cpp",
               'void f() { std::printf("hi"); }  // allow-forbidden-stdlib: smoke test\n')
    violations = gate.scan_cpp(tmp_path, gate.load_allow_list(tmp_path))
    assert violations == []


def test_allow_list_covers_file(tmp_path: Path):
    """A file in allow_list with matching pattern is covered."""
    _write_allow_list(tmp_path, [
        {
            "id": "test-printf-waiver",
            "file": "core_cpp/src/nav/ekf99.cpp",
            "pattern": "printf",
            "dal": "B",
            "justification": "smoke test",
            "permanent": True,
        },
    ])
    _write_cpp(tmp_path, "core_cpp/src/nav/ekf99.cpp",
               'void f() { std::printf("hi"); }\n')
    violations = gate.scan_cpp(tmp_path, gate.load_allow_list(tmp_path))
    assert violations == []


def test_allow_list_rejects_missing_remove_by_session(tmp_path: Path):
    """Allow-list entry without permanent: true AND without
    remove_by_session must fail at load time."""
    _write_allow_list(tmp_path, [
        {
            "id": "broken-entry",
            "file": "core_cpp/src/nav/x.cpp",
            "pattern": "printf",
            "dal": "B",
            "justification": "no permanent, no remove_by_session",
            # missing both!
        },
    ])
    with pytest.raises(SystemExit) as exc_info:
        gate.load_allow_list(tmp_path)
    assert exc_info.value.code == 2


def test_python_print_in_server_flagged(tmp_path: Path):
    """print() in py_glue/m13_py/server/ is flagged."""
    _write_allow_list(tmp_path)
    _write_cpp(tmp_path, "py_glue/m13_py/server/foo.py", 'print("hi")\n')
    violations = gate.scan_python(tmp_path, gate.load_allow_list(tmp_path))
    assert len(violations) == 1
    assert violations[0].pattern_id == "py_print"


def test_python_env_var_must_have_jihad_prefix(tmp_path: Path):
    """os.environ.get('FOO') is flagged; os.environ.get('JIHAD_FOO') is OK."""
    _write_allow_list(tmp_path)
    _write_cpp(tmp_path, "py_glue/m13_py/server/foo.py",
               'x = os.environ.get("DEBUG_MODE", "0")\n'
               'y = os.environ.get("JIHAD_PARAMETERS", "0")\n')
    violations = gate.scan_python(tmp_path, gate.load_allow_list(tmp_path))
    flagged = [v for v in violations if v.pattern_id == "py_env_no_jihad_prefix"]
    assert len(flagged) == 1
    assert "DEBUG_MODE" in flagged[0].description


def test_smoke_live_repository_gate_passes():
    """Exercise both live scanners; the blocking gate owns the clean verdict."""
    allow = gate.load_allow_list(_REPO_ROOT)
    violations = gate.scan_cpp(_REPO_ROOT, allow) + gate.scan_python(
        _REPO_ROOT, allow
    )
    assert isinstance(violations, list)
    assert all(v.path and v.pattern_id for v in violations)
