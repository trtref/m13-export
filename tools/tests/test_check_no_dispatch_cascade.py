"""Rule #59 — unit tests for `tools/check_no_dispatch_cascade.py`
(Rule #24 / J-R7.13.2).

The gate locks the J-R7.13.2 refactor that converted ~32 `if/elif` chains
on `name`/`g`/`c`/`n`/`a` discriminators in `py_glue/m13_py/server/
gnc_factories.py` into `_<KIND>_TABLE: dict[str, Any]` lookup-table
dispatch. A regression that re-introduces the cascade fails the gate.

The 5 mandatory test cases per Rule #59:
 1. negative — `_count_dispatch_chain` detects a 2+ chain on a dispatch
 variable.
 2. positive — a single `if name == "...": raise ...` is OK (not dispatch);
 a chain on a non-dispatch variable (e.g. `if status == "..."`) is OK.
 3. allow-list — the only allow-list IS the dispatch-variable name set
 (chains on names outside the set are skipped).
 4. edge — a non-string comparison + a tuple comparison return (None, 0, []).
 5. smoke — `check_gate()` runs against the live `gnc_factories.py`.
"""
from __future__ import annotations

import ast
import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_no_dispatch_cascade.py"


def _load_gate():
 spec = importlib.util.spec_from_file_location("check_no_dispatch_cascade", GATE_PATH)
 assert spec is not None and spec.loader is not None
 mod = importlib.util.module_from_spec(spec)
 sys.modules[spec.name] = mod
 spec.loader.exec_module(mod)
 return mod


@pytest.fixture()
def gate():
 return _load_gate()


def _first_if(src: str) -> ast.If:
 """Parse `src` and return the first `If` node found."""
 tree = ast.parse(src)
 candidates = [n for n in ast.walk(tree) if isinstance(n, ast.If)]
 assert candidates, "no If in source"
 return candidates[0]


_IND = " " * 4


# ---------------------------------------------------------------------------
# 1. Negative — chain on a known dispatch variable triggers
# ---------------------------------------------------------------------------


def test_negative_two_branch_chain_on_g_is_cascade(gate) -> None:
 """`g` is in DISPATCH_VAR_NAMES; a 2-branch `g == "..." elif g == "..."`
 chain is the F20 founding pattern."""
 src = (
 f"def build_guidance_backend(name):\n"
 f"{_IND}g = name.lower()\n"
 f"{_IND}if g == \"pn\":\n"
 f"{_IND*2}return build_pn()\n"
 f"{_IND}elif g == \"apn\":\n"
 f"{_IND*2}return build_apn()\n"
 )
 if_node = _first_if(src)
 var, length, branches = gate._count_dispatch_chain(if_node)
 assert var == "g"
 assert length == 2
 assert branches == ["pn", "apn"]


def test_negative_three_branch_chain_on_name_is_cascade(gate) -> None:
 """A 3-branch chain on `name` is the canonical F20 smell."""
 src = (
 f"def build(name):\n"
 f"{_IND}if name == \"a\":\n"
 f"{_IND*2}return 1\n"
 f"{_IND}elif name == \"b\":\n"
 f"{_IND*2}return 2\n"
 f"{_IND}elif name == \"c\":\n"
 f"{_IND*2}return 3\n"
 )
 if_node = _first_if(src)
 var, length, _ = gate._count_dispatch_chain(if_node)
 assert var == "name"
 assert length == 3


# ---------------------------------------------------------------------------
# 2. Positive — non-dispatch chain, single if, mixed comparisons
# ---------------------------------------------------------------------------


def test_positive_chain_on_unknown_var_returns_none(gate) -> None:
 """A chain on a name NOT in DISPATCH_VAR_NAMES (e.g. `status`) still
 produces a chain, but `scan_function` will filter it out — confirm
 _count_dispatch_chain returns the variable name (the filter is in the
 caller)."""
 src = (
 f"def fn(status):\n"
 f"{_IND}if status == \"open\":\n"
 f"{_IND*2}return 1\n"
 f"{_IND}elif status == \"closed\":\n"
 f"{_IND*2}return 2\n"
 )
 if_node = _first_if(src)
 var, length, _ = gate._count_dispatch_chain(if_node)
 assert var == "status"
 assert length == 2
 # The caller (`scan_function`) checks `var in DISPATCH_VAR_NAMES` —
 # `status` is NOT in it.
 assert "status" not in gate.DISPATCH_VAR_NAMES


def test_positive_single_if_is_not_cascade(gate) -> None:
 """A single `if name == "...": raise ValueError(...)` is fine."""
 src = (
 f"def fn(name):\n"
 f"{_IND}if name == \"deprecated\":\n"
 f"{_IND*2}raise ValueError(\"removed\")\n"
 )
 if_node = _first_if(src)
 var, length, _ = gate._count_dispatch_chain(if_node)
 assert var == "name"
 assert length == 1 # below CASCADE_MIN_CHAIN_LENGTH (2)


def test_positive_method_call_comparison_returns_none(gate) -> None:
 """`if name.lower() == "...":` is not a simple Name == str compare;
 the gate (conservative) doesn't count it as a cascade."""
 src = (
 f"def fn(name):\n"
 f"{_IND}if name.lower() == \"a\":\n"
 f"{_IND*2}return 1\n"
 f"{_IND}elif name.lower() == \"b\":\n"
 f"{_IND*2}return 2\n"
 )
 if_node = _first_if(src)
 var, length, _ = gate._count_dispatch_chain(if_node)
 assert var is None
 assert length == 0


# ---------------------------------------------------------------------------
# 3. Allow-list — the dispatch-variable name set IS the allow-list
# ---------------------------------------------------------------------------


def test_allow_list_dispatch_var_names_pinned(gate) -> None:
 """The set of variable names treated as dispatch discriminators is the
 contract; pin it so a future edit doesn't widen the scope by accident."""
 expected = {"name", "g", "c", "n", "a", "kind", "id_"}
 assert gate.DISPATCH_VAR_NAMES == frozenset(expected)
 assert gate.CASCADE_MIN_CHAIN_LENGTH == 2


# ---------------------------------------------------------------------------
# 4. Edge — different op, tuple compare, no compare at all
# ---------------------------------------------------------------------------


def test_edge_non_equality_op_not_counted(gate) -> None:
 """`if name in {"a", "b"}` is a Set-membership check, not == — not the
 F20 cascade pattern (different smell, different fix)."""
 src = (
 f"def fn(name):\n"
 f"{_IND}if name in {{\"a\", \"b\"}}:\n"
 f"{_IND*2}return 1\n"
 f"{_IND}elif name in {{\"c\", \"d\"}}:\n"
 f"{_IND*2}return 2\n"
 )
 if_node = _first_if(src)
 var, length, _ = gate._count_dispatch_chain(if_node)
 assert var is None and length == 0


def test_edge_mixed_dispatch_vars_breaks_chain(gate) -> None:
 """A chain that mixes `g == "..."` then `name == "..."` is not a
 single-cascade — `_count_dispatch_chain` requires SAME variable
 throughout."""
 src = (
 f"def fn(name):\n"
 f"{_IND}g = name.lower()\n"
 f"{_IND}if g == \"a\":\n"
 f"{_IND*2}return 1\n"
 f"{_IND}elif name == \"b\":\n"
 f"{_IND*2}return 2\n"
 )
 if_node = _first_if(src)
 var, length, _ = gate._count_dispatch_chain(if_node)
 assert var is None or length < 2


# ---------------------------------------------------------------------------
# 5. Smoke — `check_gate()` runs cleanly on the live gnc_factories.py
# ---------------------------------------------------------------------------


def test_smoke_check_gate_live_repo_runs(gate) -> None:
 """The live `gnc_factories.py` either passes (lookup tables intact +
 zero cascades) or fails LOUD with leak info — never crashes."""
 result = gate.check_gate()
 assert isinstance(result, gate.GateResult)
 assert result.scanned_file.name == "gnc_factories.py"
 assert len(result.functions_visited) >= 1


def test_smoke_cli_returns_documented_exit_codes() -> None:
 """The CLI exits 0 (pass) or 1 (cascade leak detected); no Python tb."""
 result = subprocess.run(
 [sys.executable, str(GATE_PATH)],
 capture_output=True,
 text=True,
 cwd=str(REPO_ROOT),
 timeout=30,
 )
 assert result.returncode in (0, 1)
