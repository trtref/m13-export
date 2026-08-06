# SPDX-License-Identifier: Apache-2.0
"""Contract tests for ``tools/check_global_state.py`` (Rule #45).

Pins the SHAPE of the JSF-AV §4.26 AV 207 unencapsulated-globals gate.

@req J-R7.46.x (Rule #45 — Encapsulated Global Data)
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


gate = _load_tool("check_global_state")


def _write_allow_list(repo: Path, entries: list[dict] | None = None) -> Path:
    sys_dir = repo / "docs" / "system"
    sys_dir.mkdir(parents=True, exist_ok=True)
    path = sys_dir / "GLOBAL_STATE_ALLOW_LIST.yaml"
    payload = {"schema_version": 1, "allow_list": entries or []}
    path.write_text(yaml.safe_dump(payload), encoding="utf-8")
    return path


def _write_cpp(repo: Path, rel: str, content: str) -> Path:
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return p


def test_vacuous_pass_when_scope_empty(tmp_path: Path):
    _write_allow_list(tmp_path)
    cpp_hits = gate.scan_cpp(tmp_path, gate.load_allow_list(tmp_path))
    py_hits = gate.scan_python(tmp_path, gate.load_allow_list(tmp_path))
    assert cpp_hits == []
    assert py_hits == []


def test_fail_on_extern_non_const(tmp_path: Path):
    _write_allow_list(tmp_path)
    _write_cpp(tmp_path, "core_cpp/include/jihad/nav/x.hpp",
               'extern double g_altitude_m;\n')
    hits = gate.scan_cpp(tmp_path, gate.load_allow_list(tmp_path))
    assert any(h.kind == "extern_non_const" for h in hits)


def test_skip_extern_const(tmp_path: Path):
    _write_allow_list(tmp_path)
    _write_cpp(tmp_path, "core_cpp/include/jihad/nav/x.hpp",
               'extern const double kEarthRadius_m;\n')
    hits = gate.scan_cpp(tmp_path, gate.load_allow_list(tmp_path))
    assert hits == []


def test_skip_extern_constexpr(tmp_path: Path):
    _write_allow_list(tmp_path)
    _write_cpp(tmp_path, "core_cpp/include/jihad/nav/x.hpp",
               'extern constexpr int kBufferSize = 256;\n')
    hits = gate.scan_cpp(tmp_path, gate.load_allow_list(tmp_path))
    assert hits == []


def test_fail_on_thread_local_mutable(tmp_path: Path):
    _write_allow_list(tmp_path)
    _write_cpp(tmp_path, "core_cpp/src/nav/x.cpp",
               'thread_local int g_active_phase = 0;\n')
    hits = gate.scan_cpp(tmp_path, gate.load_allow_list(tmp_path))
    assert any(h.kind == "thread_local" for h in hits)


def test_python_lru_cache_flagged(tmp_path: Path):
    _write_allow_list(tmp_path)
    _write_cpp(tmp_path, "py_glue/m13_py/server/foo.py",
               'from functools import lru_cache\n'
               '@lru_cache(maxsize=128)\n'
               'def expensive():\n'
               '    return 42\n')
    hits = gate.scan_python(tmp_path, gate.load_allow_list(tmp_path))
    assert any(h.kind == "lru_cache" for h in hits)


def test_python_global_decl_flagged(tmp_path: Path):
    _write_allow_list(tmp_path)
    _write_cpp(tmp_path, "py_glue/m13_py/server/foo.py",
               '_cache = None\n'
               'def init():\n'
               '    global _cache\n'
               '    _cache = {}\n')
    hits = gate.scan_python(tmp_path, gate.load_allow_list(tmp_path))
    assert any(h.kind == "global_decl" for h in hits)


def test_allow_list_covers_file(tmp_path: Path):
    _write_allow_list(tmp_path, [
        {
            "id": "test-lru-waiver",
            "file": "py_glue/m13_py/server/foo.py",
            "pattern": "lru_cache",
            "dal": "B",
            "justification": "smoke test",
            "permanent": True,
        },
    ])
    _write_cpp(tmp_path, "py_glue/m13_py/server/foo.py",
               '@lru_cache(maxsize=1)\n'
               'def f():\n'
               '    return 1\n')
    hits = gate.scan_python(tmp_path, gate.load_allow_list(tmp_path))
    assert hits == []


def test_allow_list_rejects_missing_permanent_and_remove(tmp_path: Path):
    _write_allow_list(tmp_path, [
        {
            "id": "broken",
            "file": "py_glue/m13_py/server/x.py",
            "pattern": "lru_cache",
            "dal": "B",
            "justification": "missing both",
        },
    ])
    with pytest.raises(SystemExit) as exc_info:
        gate.load_allow_list(tmp_path)
    assert exc_info.value.code == 2


# ---------------------------------------------------------------------------
# Regex blind-spot regressions discovered J-R7.RULE45.REGEX-FIX (2026-06-06).
#
# Founding instance: `py_glue/m13_py/server/command_verifier.py:136-138`
# declared three module-level mutables on a DAL-A surface that the original
# `_PY_MODULE_MUTABLE` regex silently missed:
#
#   * `_LOCK = threading.Lock()`           (constructor RHS)
#   * `_RECORDS: Dict[int, _CommandRecord] = {}`  (type-annotated empty dict)
#   * `_NEXT_SEQ_ID: List[int] = [1]`     (type-annotated non-empty list)
#
# The gate must catch each pattern; the four tests below pin the fix.
# ---------------------------------------------------------------------------


def test_flags_module_mutable_with_type_annotation_empty_dict(tmp_path: Path):
    """`_NAME: Dict[K, V] = {}` is a mutable shared store and must be flagged."""
    _write_allow_list(tmp_path)
    _write_cpp(tmp_path, "py_glue/m13_py/server/foo.py",
               'from typing import Dict\n'
               '_RECORDS: Dict[int, str] = {}\n')
    hits = gate.scan_python(tmp_path, gate.load_allow_list(tmp_path))
    assert any(h.kind == "module_mutable" and h.name == "_RECORDS" for h in hits), (
        f"type-annotated empty dict not flagged; hits={hits}"
    )


def test_flags_module_mutable_with_type_annotation_non_empty_list(tmp_path: Path):
    """`_NAME: List[T] = [seed]` is mutable bookkeeping (counter) — flag it."""
    _write_allow_list(tmp_path)
    _write_cpp(tmp_path, "py_glue/m13_py/server/foo.py",
               'from typing import List\n'
               '_NEXT_SEQ_ID: List[int] = [1]\n')
    hits = gate.scan_python(tmp_path, gate.load_allow_list(tmp_path))
    assert any(h.kind == "module_mutable" and h.name == "_NEXT_SEQ_ID" for h in hits), (
        f"type-annotated non-empty list not flagged; hits={hits}"
    )


def test_flags_module_mutable_threading_lock_constructor(tmp_path: Path):
    """`_LOCK = threading.Lock()` is a shared mutex — flag it."""
    _write_allow_list(tmp_path)
    _write_cpp(tmp_path, "py_glue/m13_py/server/foo.py",
               'import threading\n'
               '_LOCK = threading.Lock()\n')
    hits = gate.scan_python(tmp_path, gate.load_allow_list(tmp_path))
    assert any(h.kind == "module_mutable" and h.name == "_LOCK" for h in hits), (
        f"threading.Lock() constructor not flagged; hits={hits}"
    )


def test_flags_module_mutable_threading_event_with_annotation(tmp_path: Path):
    """`_FLAG: threading.Event = threading.Event()` — typed + constructor."""
    _write_allow_list(tmp_path)
    _write_cpp(tmp_path, "py_glue/m13_py/server/foo.py",
               'import threading\n'
               '_FLAG: threading.Event = threading.Event()\n')
    hits = gate.scan_python(tmp_path, gate.load_allow_list(tmp_path))
    assert any(h.kind == "module_mutable" and h.name == "_FLAG" for h in hits), (
        f"annotated threading.Event() not flagged; hits={hits}"
    )


# ---------------------------------------------------------------------------
# Negative tests — the fix MUST NOT turn legitimate immutables into hits.
# ---------------------------------------------------------------------------


def test_skips_typed_final_dict(tmp_path: Path):
    """`_NAME: Final[Dict[K, V]] = {}` is intentionally immutable — never flag."""
    _write_allow_list(tmp_path)
    _write_cpp(tmp_path, "py_glue/m13_py/server/foo.py",
               'from typing import Final, Dict\n'
               '_REGISTRY: Final[Dict[str, int]] = {"a": 1}\n')
    hits = gate.scan_python(tmp_path, gate.load_allow_list(tmp_path))
    assert not any(h.name == "_REGISTRY" for h in hits), (
        f"Final-annotated dict incorrectly flagged; hits={hits}"
    )


def test_skips_mapping_proxy_constructor(tmp_path: Path):
    """`_NAME = MappingProxyType({})` is read-only view — never flag."""
    _write_allow_list(tmp_path)
    _write_cpp(tmp_path, "py_glue/m13_py/server/foo.py",
               'from types import MappingProxyType\n'
               '_RO = MappingProxyType({"k": 1})\n')
    hits = gate.scan_python(tmp_path, gate.load_allow_list(tmp_path))
    assert not any(h.name == "_RO" for h in hits), (
        f"MappingProxyType incorrectly flagged; hits={hits}"
    )


def test_skips_typed_logger_assignment(tmp_path: Path):
    """`_LOG: logging.Logger = logging.getLogger(__name__)` is canonical — never flag."""
    _write_allow_list(tmp_path)
    _write_cpp(tmp_path, "py_glue/m13_py/server/foo.py",
               'import logging\n'
               '_LOG: logging.Logger = logging.getLogger(__name__)\n')
    hits = gate.scan_python(tmp_path, gate.load_allow_list(tmp_path))
    assert not any(h.name == "_LOG" for h in hits), (
        f"typed logger getLogger incorrectly flagged; hits={hits}"
    )


# ---------------------------------------------------------------------------
# Live-repo smoke (Rule #59 essential #5) — the founding instance must now
# be detectable in the actual command_verifier.py source, proving the fix
# works against real-world code, not just synthetic fixtures.
# ---------------------------------------------------------------------------


def test_command_verifier_module_mutables_now_detected():
    """End-to-end: the J-R7.RULE45.REGEX-FIX founding instance is detectable.

    This scans the repo's actual ``command_verifier.py`` with an EMPTY
    allow-list — proving the regex itself (not allow-list policy) can see
    the three founding-instance declarations. The real gate run uses the
    full allow-list which covers them via the
    ``server-thread-safe-stores-J-R7.RULE45.REGEX-FIX`` entry; that
    coverage is a separate policy decision, not a regex check.

    If a future refactor moves those declarations elsewhere, this test
    must be updated in lockstep (the gate-coverage contract).
    """
    cv_path = _REPO_ROOT / "py_glue" / "m13_py" / "server" / "command_verifier.py"
    assert cv_path.exists(), f"founding-instance file missing: {cv_path}"

    # Scan with an empty allow-list to isolate the regex's behaviour.
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        sandbox = Path(tmp)
        _write_allow_list(sandbox)
        # Mirror the real path under the sandbox so `_PY_SCOPE` matches.
        target = sandbox / "py_glue" / "m13_py" / "server" / "command_verifier.py"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(cv_path.read_text(encoding="utf-8"), encoding="utf-8")
        hits = gate.scan_python(sandbox, gate.load_allow_list(sandbox))

    cv_hits = [h for h in hits
               if "command_verifier.py" in str(h.path) and h.kind == "module_mutable"]
    names = {h.name for h in cv_hits}
    expected = {"_LOCK", "_RECORDS", "_NEXT_SEQ_ID"}
    assert expected.issubset(names), (
        f"founding-instance regression: expected regex to see {expected}, "
        f"saw {names}. Either the regex fix regressed, or someone moved "
        f"the declarations and didn't update this test."
    )
