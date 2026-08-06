"""Rule #59 — unit tests for `tools/check_no_silent_except.py`
(Rule #13 / J-R7.7.2).

The gate bans silent broad-`except` handlers on DAL ≥ B paths. The F9
"silent fallback" pattern (the 2026-05-19 burn.py silent firmware-build
hazard) is the founding instance: a `try/except Exception: pass` (or
`return None` / `continue`) swallows the failure silently while marking
the operation `status=SUCCESS`. The gate's AST walker classifies each
broad-`except` handler body as `fail_loud` (raises / audits / publishes /
returns a typed-error result) or `silent` (rejected), with two severity
tiers (`definite` = the F9 pattern verbatim, `probable` = body does
something non-trivial but no fail-loud signal).

The 5 mandatory test cases per Rule #59:
 1. negative — bare `except Exception: pass` is flagged definite.
 2. positive — `except SpecificError: raise HTTPException(...)` is OK;
 also `audit_log(...) + status=FAILED` is OK.
 3. waiver — inline `# allow-silent-except: <reason>` is honored;
 `__init__`/`__post_init__`/`__del__`/`__exit__` are bypassed.
 4. edge — non-broad excepts skipped; `log-only + return None`
 (F9 revival) is detected even though logger.* hints exist;
 malformed Python file produces 0 hits (no crash).
 5. smoke — the gate's CLI runs on the live server + tools tree.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_no_silent_except.py"


def _load_gate():
 spec = importlib.util.spec_from_file_location("check_no_silent_except", GATE_PATH)
 assert spec is not None and spec.loader is not None
 mod = importlib.util.module_from_spec(spec)
 sys.modules[spec.name] = mod
 spec.loader.exec_module(mod)
 return mod


@pytest.fixture()
def gate():
 return _load_gate()


# ---------------------------------------------------------------------------
# 1. Negative — bare `except Exception: pass` is the F9 founding pattern
# ---------------------------------------------------------------------------


_IND = " " * 4
_IND2 = " " * 8

_NEGATIVE_PASS = (
 f"def build():\n"
 f"{_IND}try:\n"
 f"{_IND2}do_thing()\n"
 f"{_IND}except Exception:\n"
 f"{_IND2}pass\n"
)

_NEGATIVE_RETURN_NONE = (
 f"def load():\n"
 f"{_IND}try:\n"
 f"{_IND2}fetch()\n"
 f"{_IND}except Exception:\n"
 f"{_IND2}return None\n"
)

_NEGATIVE_BARE_EXCEPT = (
 f"def commit():\n"
 f"{_IND}try:\n"
 f"{_IND2}write_log()\n"
 f"{_IND}except:\n"
 f"{_IND2}pass\n"
)


def test_negative_except_pass_is_definite(tmp_path: Path, gate) -> None:
 f = tmp_path / "burn.py"
 f.write_text(_NEGATIVE_PASS, encoding="utf-8")
 hits = gate._scan_module(f)
 assert len(hits) == 1
 assert hits[0].severity == "definite"
 assert "pass" in hits[0].body_summary.lower()


def test_negative_except_return_none_is_definite(tmp_path: Path, gate) -> None:
 """`return None` (or bare `return`) is the F9 "lying default" shape."""
 f = tmp_path / "missions.py"
 f.write_text(_NEGATIVE_RETURN_NONE, encoding="utf-8")
 hits = gate._scan_module(f)
 assert len(hits) == 1
 assert hits[0].severity == "definite"
 assert "lying default" in hits[0].body_summary.lower()


def test_negative_bare_except_pass_is_definite(tmp_path: Path, gate) -> None:
 """`except:` (no class) is the broadest broad-except and is flagged."""
 f = tmp_path / "audit.py"
 f.write_text(_NEGATIVE_BARE_EXCEPT, encoding="utf-8")
 hits = gate._scan_module(f)
 assert len(hits) == 1
 assert hits[0].severity == "definite"


# ---------------------------------------------------------------------------
# 2. Positive — fail-loud handlers (raise / audit / FAILED status)
# ---------------------------------------------------------------------------

_POSITIVE_RAISE = (
 f"def safe():\n"
 f"{_IND}try:\n"
 f"{_IND2}do_thing()\n"
 f"{_IND}except Exception as e:\n"
 f"{_IND2}raise HTTPException(422, str(e))\n"
)

_POSITIVE_AUDIT = (
 f"def safe():\n"
 f"{_IND}try:\n"
 f"{_IND2}do_thing()\n"
 f"{_IND}except Exception as e:\n"
 f"{_IND2}audit_log(actor='system', notes=str(e))\n"
 f"{_IND2}job.status = 'FAILED'\n"
)

_POSITIVE_SPECIFIC = (
 f"def safe():\n"
 f"{_IND}try:\n"
 f"{_IND2}do_thing()\n"
 f"{_IND}except ValueError:\n"
 f"{_IND2}pass\n"
)


def test_positive_raise_in_handler_passes(tmp_path: Path, gate) -> None:
 f = tmp_path / "ok.py"
 f.write_text(_POSITIVE_RAISE, encoding="utf-8")
 assert gate._scan_module(f) == []


def test_positive_audit_call_passes(tmp_path: Path, gate) -> None:
 f = tmp_path / "ok.py"
 f.write_text(_POSITIVE_AUDIT, encoding="utf-8")
 assert gate._scan_module(f) == []


def test_positive_specific_exception_never_broad(tmp_path: Path, gate) -> None:
 """`except ValueError:` is NOT a broad handler — the gate skips it
 entirely (the author made a deliberate choice about which failure
 mode to handle)."""
 f = tmp_path / "specific.py"
 f.write_text(_POSITIVE_SPECIFIC, encoding="utf-8")
 assert gate._scan_module(f) == []


# ---------------------------------------------------------------------------
# 3. Waiver — inline `# allow-silent-except:` + bypass functions
# ---------------------------------------------------------------------------

_WAIVER_MARKER = (
 f"def cleanup():\n"
 f"{_IND}try:\n"
 f"{_IND2}close_fd()\n"
 f"{_IND}except Exception: # allow-silent-except: close() cannot recover (J-R7.x)\n"
 f"{_IND2}pass\n"
)

_IND3 = " " * 12

_WAIVER_INIT = (
 f"class Foo:\n"
 f"{_IND}def __init__(self):\n"
 f"{_IND2}try:\n"
 f"{_IND3}self.x = compute()\n"
 f"{_IND2}except Exception:\n"
 f"{_IND3}self.x = None\n"
)


def test_waiver_inline_marker_suppresses_hit(tmp_path: Path, gate) -> None:
 f = tmp_path / "waived.py"
 f.write_text(_WAIVER_MARKER, encoding="utf-8")
 assert gate._scan_module(f) == []


def test_waiver_init_function_bypassed(tmp_path: Path, gate) -> None:
 """`__init__` / `__post_init__` / `__del__` / `__exit__` are bypassed —
 raising in those contexts is worse than silencing."""
 f = tmp_path / "ctor.py"
 f.write_text(_WAIVER_INIT, encoding="utf-8")
 assert gate._scan_module(f) == []


# ---------------------------------------------------------------------------
# 4. Edge — non-broad excepts, log-only F9 revival, malformed input
# ---------------------------------------------------------------------------

_EDGE_F9_REVIVAL = (
 f"def load_key():\n"
 f"{_IND}try:\n"
 f"{_IND2}return read_signing_key()\n"
 f"{_IND}except Exception:\n"
 f"{_IND2}logger.exception('signing key load failed')\n"
 f"{_IND2}return None\n"
)


def test_edge_log_only_then_return_is_f9_revival(tmp_path: Path, gate) -> None:
 """`logger.exception(...) + return None` is the F9-revival pattern
 (J-R7.SIGNING-KEY-FAILLOUD coverage-gap closure). The log went to
 a file but the caller cannot distinguish the lying-default `None`
 from a legitimate empty return — the gate flags it definite."""
 f = tmp_path / "revival.py"
 f.write_text(_EDGE_F9_REVIVAL, encoding="utf-8")
 hits = gate._scan_module(f)
 assert len(hits) == 1
 assert hits[0].severity == "definite"
 assert "F9 revival" in hits[0].body_summary


def test_edge_malformed_python_yields_zero_hits(tmp_path: Path, gate) -> None:
 """A syntax-error file counts as 0 hits (the gate degrades gracefully —
 the syntax error itself will be caught by another tool)."""
 f = tmp_path / "broken.py"
 f.write_text("def f(:\n syntax error here\n", encoding="utf-8")
 assert gate._scan_module(f) == []


def test_edge_excluded_path_skipped_in_iter_scope(tmp_path: Path, gate) -> None:
 """Files matching `_EXCLUDE_PATH_HINTS` (`/tests/`, `_runner.py`,
 `conftest.py`, `__pycache__/`) are filtered out by `_iter_scope`."""
 scope = tmp_path / "py_glue" / "m13_py" / "server"
 scope.mkdir(parents=True)
 # In-scope: regular module
 (scope / "good.py").write_text("def f(): pass\n", encoding="utf-8")
 # Out-of-scope: tests/ subdirectory
 (scope / "tests").mkdir()
 (scope / "tests" / "test_x.py").write_text(
 "try:\n pass\nexcept Exception:\n pass\n", encoding="utf-8"
 )
 # Out-of-scope: _runner.py suffix
 (scope / "monte_carlo_runner.py").write_text(
 "try:\n pass\nexcept Exception:\n pass\n", encoding="utf-8"
 )
 yielded = list(gate._iter_scope(tmp_path, ["py_glue/m13_py/server"]))
 names = {p.name for p in yielded}
 assert "good.py" in names
 assert "monte_carlo_runner.py" not in names
 assert "test_x.py" not in names


# ---------------------------------------------------------------------------
# 5. Smoke — the gate's CLI runs against the live tree
# ---------------------------------------------------------------------------


def test_smoke_report_mode_always_exits_zero() -> None:
 """`--report` mode prints findings + exits 0 (audit mode). This is what
 CI uses while the broader sweep lands."""
 result = subprocess.run(
 [sys.executable, str(GATE_PATH), "--report"],
 capture_output=True,
 text=True,
 cwd=str(REPO_ROOT),
 timeout=30,
 )
 assert result.returncode == 0


def test_smoke_check_default_mode_returns_int() -> None:
 """The default (`--scope all`) mode either exits 0 (clean) or 1
 (definite F9 patterns found). No crash, no exit 2 (usage error)."""
 result = subprocess.run(
 [sys.executable, str(GATE_PATH)],
 capture_output=True,
 text=True,
 cwd=str(REPO_ROOT),
 timeout=30,
 )
 assert result.returncode in (0, 1)
