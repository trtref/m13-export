"""Rule #59 unit tests for ``tools/check_fault_observable_map.py``
(J-CPG Phase 4).

The fault × observable completeness gate enforces pattern P6 from
[[seven-systemic-gap-patterns]]: every fault that is `status: wired`
in FAULT_INJECTION_INVENTORY.yaml must have at least one declared
observable surface in FAULT_OBSERVABLE_MAP.yaml. Without this, a
future commit could silently break the fault → operator surface
bridge.

This test pins (per Rule #59 — minimum 5 cases):

  1. POSITIVE-live — the committed registries pass ``--check``.
  2. NEGATIVE-missing-observable — a synthetic inventory with a new
     wired fault NOT listed in the map fails (gate is not vacuous).
  3. NEGATIVE-orphan — a fault_id in the map but no longer in the
     wired inventory is flagged (catches the reverse drift).
  4. PARSER — block scalar markers don't stall the parser; canonical
     kinds enforce the kind set.
  5. SMOKE — CLI runs end-to-end without traceback.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOL_PATH = REPO_ROOT / "tools" / "check_fault_observable_map.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location(
        "check_fault_observable_map", TOOL_PATH
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------------------
# 1. POSITIVE — live tree passes
# ---------------------------------------------------------------------------


def test_live_tree_passes_strict_mode() -> None:
    proc = subprocess.run(
        [sys.executable, str(TOOL_PATH), "--check"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, (
        f"strict mode failed unexpectedly:\n"
        f"stdout:\n{proc.stdout}\n"
        f"stderr:\n{proc.stderr}"
    )
    assert "wired faults" in proc.stderr


# ---------------------------------------------------------------------------
# 2. NEGATIVE — missing-observable
# ---------------------------------------------------------------------------


def test_synthetic_missing_observable_fails(tmp_path: Path) -> None:
    """A wired fault with NO default and NO per-entry observable fails."""
    mod = _load_gate()
    inventory = tmp_path / "INVENTORY.yaml"
    inventory.write_text(
        textwrap.dedent(
            """\
            entries:
              - id: Z.1
                status: wired
              - id: Z.2
                status: wired
              - id: Z.3
                status: pending
            """
        ),
        encoding="utf-8",
    )
    omap = tmp_path / "MAP.yaml"
    # No defaults; only Z.1 is in entries
    omap.write_text(
        textwrap.dedent(
            """\
            schema_version: 1
            entries:
              - fault_id: Z.1
                observables:
                  - kind: log_event
                    source: somewhere
                    description: a log event
            """
        ),
        encoding="utf-8",
    )
    verdict = mod.compute_verdict(inventory_path=inventory, map_path=omap)
    assert verdict.ok is False
    missing = [i for i in verdict.issues if i.kind == "missing_observable"]
    assert {i.fault_id for i in missing} == {"Z.2"}


def test_synthetic_missing_observable_satisfied_by_defaults(tmp_path: Path) -> None:
    """When `defaults` declares an observable, every wired fault inherits
    it even without per-entry rows. This is the bootstrap pattern."""
    mod = _load_gate()
    inventory = tmp_path / "INVENTORY.yaml"
    inventory.write_text(
        textwrap.dedent(
            """\
            entries:
              - id: Z.1
                status: wired
              - id: Z.2
                status: wired
            """
        ),
        encoding="utf-8",
    )
    omap = tmp_path / "MAP.yaml"
    omap.write_text(
        textwrap.dedent(
            """\
            schema_version: 1
            defaults:
              observables:
                - kind: log_event
                  source: shared
                  description: shared log
            entries: []
            """
        ),
        encoding="utf-8",
    )
    verdict = mod.compute_verdict(inventory_path=inventory, map_path=omap)
    assert verdict.ok is True
    assert verdict.default_observable_count == 1


# ---------------------------------------------------------------------------
# 3. NEGATIVE — orphan map entry
# ---------------------------------------------------------------------------


def test_synthetic_orphan_in_map_fails(tmp_path: Path) -> None:
    """fault_id in map but no longer wired in the inventory is flagged."""
    mod = _load_gate()
    inventory = tmp_path / "INVENTORY.yaml"
    inventory.write_text(
        textwrap.dedent(
            """\
            entries:
              - id: Z.1
                status: wired
              - id: Z.2
                status: pending
            """
        ),
        encoding="utf-8",
    )
    omap = tmp_path / "MAP.yaml"
    omap.write_text(
        textwrap.dedent(
            """\
            schema_version: 1
            defaults:
              observables:
                - kind: log_event
                  source: x
                  description: y
            entries:
              - fault_id: Z.1
                observables: []
              - fault_id: Z.2
                observables: []
            """
        ),
        encoding="utf-8",
    )
    verdict = mod.compute_verdict(inventory_path=inventory, map_path=omap)
    orphan = [i for i in verdict.issues if i.kind == "orphan_in_map"]
    assert {i.fault_id for i in orphan} == {"Z.2"}


# ---------------------------------------------------------------------------
# 4. PARSER — canonical kinds enforced
# ---------------------------------------------------------------------------


def test_parser_rejects_unknown_kind(tmp_path: Path) -> None:
    mod = _load_gate()
    omap = tmp_path / "MAP.yaml"
    omap.write_text(
        textwrap.dedent(
            """\
            schema_version: 1
            defaults:
              observables:
                - kind: not_a_real_kind
                  source: x
                  description: y
            entries: []
            """
        ),
        encoding="utf-8",
    )
    with pytest.raises(SystemExit):
        mod.load_observable_map(omap)


def test_parser_requires_description(tmp_path: Path) -> None:
    mod = _load_gate()
    omap = tmp_path / "MAP.yaml"
    omap.write_text(
        textwrap.dedent(
            """\
            schema_version: 1
            defaults:
              observables:
                - kind: log_event
                  source: a
            entries: []
            """
        ),
        encoding="utf-8",
    )
    with pytest.raises(SystemExit):
        mod.load_observable_map(omap)


def test_parser_requires_source_for_log_event(tmp_path: Path) -> None:
    mod = _load_gate()
    omap = tmp_path / "MAP.yaml"
    omap.write_text(
        textwrap.dedent(
            """\
            schema_version: 1
            defaults:
              observables:
                - kind: log_event
                  description: y
            entries: []
            """
        ),
        encoding="utf-8",
    )
    with pytest.raises(SystemExit):
        mod.load_observable_map(omap)


def test_parser_requires_location_for_ui_kinds(tmp_path: Path) -> None:
    mod = _load_gate()
    omap = tmp_path / "MAP.yaml"
    omap.write_text(
        textwrap.dedent(
            """\
            schema_version: 1
            defaults:
              observables:
                - kind: ui_authoring
                  description: y
            entries: []
            """
        ),
        encoding="utf-8",
    )
    with pytest.raises(SystemExit):
        mod.load_observable_map(omap)


# ---------------------------------------------------------------------------
# 5. SMOKE — CLI end-to-end
# ---------------------------------------------------------------------------


def test_cli_smoke_no_args() -> None:
    proc = subprocess.run(
        [sys.executable, str(TOOL_PATH)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0
    assert "Fault × observable map" in proc.stdout


def test_cli_smoke_json() -> None:
    import json as _json

    proc = subprocess.run(
        [sys.executable, str(TOOL_PATH), "--json"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0
    payload = _json.loads(proc.stdout)
    assert {"wired_count", "mapped_count", "ok", "issues"} <= set(payload)
    assert payload["ok"] is True
