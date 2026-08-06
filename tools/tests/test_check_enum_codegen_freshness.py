from __future__ import annotations

import sys

from tools import check_enum_codegen_freshness as gate


def test_negative_generator_drift_fails(monkeypatch) -> None:
    monkeypatch.setattr(gate, "CPP_ENUM_GENERATORS", ["tools/fake.py"])
    monkeypatch.setattr(gate, "run_generator", lambda _rel, *, check_only: 1)
    monkeypatch.setattr(sys, "argv", ["check_enum_codegen_freshness.py"])
    assert gate.main() == 1


def test_positive_all_generators_fresh_pass(monkeypatch) -> None:
    monkeypatch.setattr(gate, "CPP_ENUM_GENERATORS", ["tools/fake.py"])
    monkeypatch.setattr(gate, "run_generator", lambda _rel, *, check_only: 0)
    monkeypatch.setattr(sys, "argv", ["check_enum_codegen_freshness.py"])
    assert gate.main() == 0


def test_edge_empty_generator_registry_passes(monkeypatch) -> None:
    monkeypatch.setattr(gate, "CPP_ENUM_GENERATORS", [])
    monkeypatch.setattr(sys, "argv", ["check_enum_codegen_freshness.py"])
    assert gate.main() == 0


def test_smoke_live_cpp_enum_generator_check_passes() -> None:
    assert gate.run_generator(
        "tools/cpp_enum_codegen.py",
        check_only=True,
    ) == 0


def test_negative_autofix_that_reports_failure_stays_loud(monkeypatch) -> None:
    monkeypatch.setattr(gate, "CPP_ENUM_GENERATORS", ["tools/fake.py"])
    monkeypatch.setattr(gate, "run_generator", lambda _rel, *, check_only: 1)
    monkeypatch.setattr(
        sys,
        "argv",
        ["check_enum_codegen_freshness.py", "--autofix"],
    )
    assert gate.main() == 1
