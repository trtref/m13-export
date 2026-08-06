"""Regression tests for the root pytest durable-store boundary.

The suite contains destructive ``*_reset_for_tests`` helpers and at least one
test that deliberately calls its public ``monkeypatch.undo()``.  The root
guard must keep every service on a per-test SQLite path throughout both cases;
otherwise a test run can erase or append to the development evidence stores.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from m13_py.server import audit, burn, missions, scenarios, vehicles


def test_durable_paths_survive_test_monkeypatch_undo(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    expected = {
        audit: tmp_path / "audit_chain.db",
        missions: tmp_path / "missions.db",
        vehicles: tmp_path / "vehicles.db",
        scenarios: tmp_path / "scenarios.db",
        burn: tmp_path / "burns.db",
    }
    path_attrs = {
        audit: "_DB_PATH",
        missions: "_DB_PATH",
        vehicles: "_DB_PATH",
        scenarios: "_DB_PATH",
        burn: "_BURN_DB_PATH",
    }

    # Exercise the exact operation that previously dismantled the root guard.
    monkeypatch.setenv("JIHAD_TEST_LOCAL_PATCH", "active")
    monkeypatch.undo()

    for module, expected_path in expected.items():
        assert getattr(module, path_attrs[module]) == expected_path

    audit._reset_for_tests()
    missions._reset_for_tests()
    vehicles._reset_for_tests()
    scenarios._reset_for_tests()
    burn._reset_for_tests()
    assert burn._BURN_DB_INITIALIZED is False


def test_root_guard_eagerly_loads_and_patches_every_durable_service(
    tmp_path: Path,
) -> None:
    expected_modules = {
        "m13_py.server.audit": ("_DB_PATH", "audit_chain.db"),
        "m13_py.server.missions": ("_DB_PATH", "missions.db"),
        "m13_py.server.vehicles": ("_DB_PATH", "vehicles.db"),
        "m13_py.server.scenarios": ("_DB_PATH", "scenarios.db"),
        "m13_py.server.burn": ("_BURN_DB_PATH", "burns.db"),
    }
    for name, (path_attr, filename) in expected_modules.items():
        assert name in sys.modules, f"root guard did not eagerly import {name}"
        assert getattr(sys.modules[name], path_attr) == tmp_path / filename


def test_no_duplicate_durable_server_namespace() -> None:
    duplicates = sorted(
        name
        for name in sys.modules
        if name.startswith("py_glue.m13_py.server")
    )
    assert duplicates == [], (
        "Tests must import the canonical m13_py.server namespace; duplicate "
        f"module stores bypass the root SQLite guard: {duplicates}"
    )
