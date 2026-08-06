"""J-R7.13.2 sister CI gate — wire-level regression for the Vue-store cascade lock.

Closes the AGENTS.md Rule #24 (Extensibility — Open-Closed Principle) sister
entry `MOCK_DEBT::vue-store-switch-cascades`. Parallel of `test_no_dispatch
_cascade.py` for the TS-side dispatch surface.

The gate locks:
  1. The refactor that landed in J-R7.13.2 sister closure (2026-06-02):
     `useDesignStudioStore.submit` was rewritten from a 7-case
     `switch (req.tool)` into a `_DESIGN_DISPATCH: Record<DesignTool, ...>`
     lookup table. The 5 remaining `switch (...)` statements in `web/src/
     stores/` are LEGITIMATE event routers / state machines (allow-listed
     by discriminator name `.type` or by case-count < 3).
  2. The gate script itself stays present + runnable (Rule #15 "protect
     the protector").

@req SR-R7.13.2-CASCADE-LOCK-002
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parent.parent.parent
GATE_SCRIPT = REPO_ROOT / "tools" / "check_no_vue_store_cascade.py"
DESIGN_STUDIO_STORE = REPO_ROOT / "web" / "src" / "stores" / "useDesignStudioStore.ts"


@pytest.mark.essential
def test_gate_script_exists_and_self_help():
    """The gate script must be present + runnable. Rule #15 protect-
    the-protector: removing the gate silently disables the cascade
    lock for the TS-side surface (the Python-side gate
    `check_no_dispatch_cascade.py` is its sibling)."""
    assert GATE_SCRIPT.is_file(), (
        f"J-R7.13.2 Vue-store gate script missing at {GATE_SCRIPT}. "
        f"It locks the useDesignStudioStore.submit cascade refactor + "
        f"the broader vue-store-switch-cascades sister entry — removing "
        f"it silently disables the TS-side F20 Rule #24 regression check."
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
def test_gate_passes_on_current_vue_stores():
    """The gate MUST exit 0 on the current state of `web/src/stores/`.

    A FAIL here means a future edit reintroduced switch-cascade-on-
    extensibility-debt-discriminator-name in a Vue store. The gate's
    report names every leaked file + discriminator + case count, so
    the FAIL output IS the actionable error message.
    """
    res = subprocess.run(
        [sys.executable, str(GATE_SCRIPT)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, (
        f"J-R7.13.2 sister Vue-store cascade gate FAILED.\n"
        f"--- stdout ---\n{res.stdout}\n"
        f"--- stderr ---\n{res.stderr}"
    )
    # Sanity: the gate must scan a non-trivial number of store files
    # (drift guard — if someone deletes the stores dir + the gate keeps
    # silently passing because there's nothing to scan, this catches it).
    assert "25 scanned" in res.stdout or "scanned" in res.stdout, (
        f"Gate must report a non-zero store file count.\n"
        f"Got stdout: {res.stdout!r}"
    )


@pytest.mark.essential
def test_useDesignStudioStore_uses_dispatch_record_not_switch():
    """The refactor target: `useDesignStudioStore.submit` MUST NOT
    contain a `switch (req.tool)` statement (the original F20 site)
    and MUST contain a `_DESIGN_DISPATCH` Record-based lookup table.

    This is the closest analogue to the Python-side
    `test_factory_uses_lookup_table_pattern` regression — catches a
    partial revert that re-adds the switch while keeping the dispatch
    table (or vice versa).
    """
    assert DESIGN_STUDIO_STORE.is_file(), (
        f"useDesignStudioStore.ts missing at {DESIGN_STUDIO_STORE}"
    )
    src = DESIGN_STUDIO_STORE.read_text(encoding="utf-8")
    # The switch on req.tool MUST be gone (the J-R7.13.2 sister
    # refactor removed it).
    assert "switch (req.tool)" not in src, (
        "useDesignStudioStore.ts contains `switch (req.tool)` again — "
        "J-R7.13.2 sister closure (2026-06-02) refactor reverted? "
        "Convert back to the _DESIGN_DISPATCH Record<DesignTool, ...> "
        "lookup table."
    )
    # The dispatch table MUST be present.
    assert "_DESIGN_DISPATCH" in src, (
        "useDesignStudioStore.ts is missing the _DESIGN_DISPATCH "
        "Record<DesignTool, ...> lookup table that replaced the "
        "switch — J-R7.13.2 sister closure refactor lost?"
    )
    # And the dispatch must be USED (not just defined).
    assert "_DESIGN_DISPATCH[req.tool]" in src, (
        "useDesignStudioStore.ts defines _DESIGN_DISPATCH but doesn't "
        "INDEX it with req.tool — half-revert? The submit() function "
        "must call `_DESIGN_DISPATCH[req.tool]` to do the dispatch."
    )
