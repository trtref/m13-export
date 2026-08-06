"""J-R7.13.2 wire-level regression for the gnc_factories cascade gate.

Locks the AGENTS.md Rule #24 (Extensibility — Open-Closed Principle)
refactor that landed in J-R7.13.2 (2026-06-02). The refactor converted
4 if-else cascade dispatches in `py_glue/m13_py/server/gnc_factories.py`
into `_<KIND>_TABLE: dict[str, Any]` lookup tables.

This test bucket pins:
  1. The gate script itself (`tools/check_no_dispatch_cascade.py`) is
     present + executable + exits 0 on the current factories.
  2. The 4 factory functions actually use the lookup-table pattern
     (regression guard: AST-level check that imports the functions
     and verifies the dispatch SHAPE).
  3. The factories correctly raise `ValueError` with a "Supported: ..."
     message on unknown ids — proves the lookup-table miss path is
     wired (Rule #13 fail-loud).

@req SR-R7.13.2-CASCADE-LOCK-001
"""
from __future__ import annotations

import ast
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parent.parent.parent
GATE_SCRIPT = REPO_ROOT / "tools" / "check_no_dispatch_cascade.py"
GNC_FACTORIES_PY = REPO_ROOT / "py_glue" / "m13_py" / "server" / "gnc_factories.py"

TARGETED_FUNCTIONS: frozenset[str] = frozenset({
    "build_navigation_backend",
    "build_guidance_backend",
    "build_autopilot_backend",
    "build_allocator_backend",
})


# ---------------------------------------------------------------------------
# Gate script presence + behaviour
# ---------------------------------------------------------------------------
@pytest.mark.essential
def test_gate_script_exists_and_passes_self_help():
    """J-R7.13.2 — the gate script must be present + runnable.

    Rule #15 "protect the protector": removing the gate silently disables
    the cascade lock. This test catches that by exercising the --help
    path directly via subprocess + asserting the session id is in the
    self-identification string.
    """
    assert GATE_SCRIPT.is_file(), (
        f"J-R7.13.2 gate script missing at {GATE_SCRIPT}. "
        f"It locks the gnc_factories.py cascade refactor — removing it "
        f"silently disables the F20 Rule #24 regression check."
    )
    res = subprocess.run(
        [sys.executable, str(GATE_SCRIPT), "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"--help failed: {res.stderr}"
    assert "J-R7.13.2" in res.stdout, (
        "Gate script must self-identify with the session id in --help "
        "output (Rule #11 traceability)."
    )


@pytest.mark.essential
def test_gate_passes_on_current_gnc_factories():
    """J-R7.13.2 — the gate MUST exit 0 on the current factories.

    A FAIL here means a future edit reintroduced cascade-style dispatch
    in gnc_factories.py. The gate's report names every leaked function
    + dispatch variable + chain length, so the FAIL output IS the
    actionable error message — no extra debug needed.
    """
    res = subprocess.run(
        [sys.executable, str(GATE_SCRIPT)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, (
        f"J-R7.13.2 cascade gate FAILED on current gnc_factories.py.\n"
        f"--- stdout ---\n{res.stdout}\n"
        f"--- stderr ---\n{res.stderr}"
    )
    # Sanity: the PASS report MUST mention all 4 targeted functions +
    # 4 lookup tables. A degenerate "PASS with 0 functions visited"
    # would mean the scope file changed or the scan logic broke.
    for fn in TARGETED_FUNCTIONS:
        assert fn in res.stdout, (
            f"Gate PASS report missing function `{fn}` — scope drift?"
        )
    assert "4 `_<KIND>_TABLE` lookups found" in res.stdout, (
        "Gate PASS must confirm all 4 lookup tables present."
    )


# ---------------------------------------------------------------------------
# AST-level shape regression — independent of the gate script
# ---------------------------------------------------------------------------
def _load_factory_functions() -> dict[str, ast.FunctionDef]:
    """Parse gnc_factories.py + return {name: FunctionDef} for each
    targeted factory. AST-level so we exercise the file as text, not
    via import (no side effects, no pybind dependency)."""
    src = GNC_FACTORIES_PY.read_text(encoding="utf-8")
    tree = ast.parse(src, filename=str(GNC_FACTORIES_PY))
    out: dict[str, ast.FunctionDef] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name in TARGETED_FUNCTIONS:
            out[node.name] = node
    return out


@pytest.mark.essential
@pytest.mark.parametrize("fn_name", sorted(TARGETED_FUNCTIONS))
def test_factory_uses_lookup_table_pattern(fn_name: str):
    """Each targeted factory MUST contain a `_<KIND>_TABLE: dict[str, Any]
    = {...}` assignment + a `_TABLE.get(...)` lookup. Catches partial
    reverts that delete the table while keeping the dispatch (or vice
    versa).
    """
    fns = _load_factory_functions()
    assert fn_name in fns, (
        f"Function `{fn_name}` not found in gnc_factories.py — scope drift?"
    )
    func = fns[fn_name]

    # Walk the function body for `*_TABLE` assignments + `*_TABLE.get(...)`
    # calls. Both must be present.
    has_table_def = False
    has_table_get = False
    for node in ast.walk(func):
        # Table definition (AnnAssign for typed, Assign for untyped).
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            if node.target.id.endswith("_TABLE"):
                has_table_def = True
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name) and t.id.endswith("_TABLE"):
                    has_table_def = True
        # Table lookup: `_TABLE.get(...)` (the .get attribute call).
        if (isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "get"
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id.endswith("_TABLE")):
            has_table_get = True

    assert has_table_def, (
        f"`{fn_name}` lost its `_<KIND>_TABLE: dict[str, Any] = {{...}}` "
        f"definition — J-R7.13.2 lookup-table pattern reverted?"
    )
    assert has_table_get, (
        f"`{fn_name}` lost its `_<KIND>_TABLE.get(...)` dispatch — "
        f"J-R7.13.2 lookup-table pattern reverted?"
    )


# ---------------------------------------------------------------------------
# Runtime contract — unknown ids fail loudly (Rule #13)
# ---------------------------------------------------------------------------
@pytest.mark.essential
def test_unknown_guidance_id_raises_value_error_with_supported_list():
    """Rule #13 fail-loud — unknown guidance id raises ValueError + the
    error message names the supported list (so the operator can pick
    a valid id from the same error).
    """
    # Import is deferred to skip cleanly if the C++ pybind module isn't
    # available (CI lint-only worker).
    try:
        from m13_py.server.gnc_factories import build_guidance_backend
    except ImportError as e:
        pytest.skip(f"gnc_factories not importable: {e}")

    with pytest.raises(ValueError) as exc_info:
        build_guidance_backend("totally-unknown-guidance-id")
    msg = str(exc_info.value)
    assert "Unknown guidance backend" in msg, (
        f"Error message must name the backend kind. Got: {msg!r}"
    )
    assert "Supported:" in msg, (
        "Error message must list supported ids so the operator can "
        f"pick a valid one. Got: {msg!r}"
    )
    # Supported list must include at least the canonical ids.
    assert "passthrough" in msg, (
        f"Supported list must include 'passthrough'. Got: {msg!r}"
    )


@pytest.mark.essential
def test_unknown_autopilot_id_raises_value_error_with_supported_list():
    """Same Rule #13 contract for the autopilot factory."""
    try:
        from m13_py.server.gnc_factories import build_autopilot_backend
    except ImportError as e:
        pytest.skip(f"gnc_factories not importable: {e}")

    with pytest.raises(ValueError) as exc_info:
        build_autopilot_backend("totally-unknown-controller-id")
    msg = str(exc_info.value)
    assert "Unknown control backend" in msg
    assert "Supported:" in msg
    assert "pid-cascade" in msg


@pytest.mark.essential
def test_unknown_allocator_id_raises_value_error_with_supported_list():
    """Same Rule #13 contract for the allocator factory."""
    try:
        from m13_py.server.gnc_factories import build_allocator_backend
    except ImportError as e:
        pytest.skip(f"gnc_factories not importable: {e}")

    with pytest.raises(ValueError) as exc_info:
        build_allocator_backend("totally-unknown-allocator-id")
    msg = str(exc_info.value)
    assert "Unknown allocation backend" in msg
    assert "Supported:" in msg
    assert "fins" in msg
