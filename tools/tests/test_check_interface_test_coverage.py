"""Rule #59 tests for the Rule #30 interface-contract coverage gate."""

from __future__ import annotations

import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import check_interface_test_coverage as gate  # noqa: E402


def _sandbox(monkeypatch, tmp_path: Path) -> tuple[Path, Path]:
    include = tmp_path / "core_cpp" / "include" / "jihad"
    tests = tmp_path / "core_cpp" / "tests" / "interfaces"
    include.mkdir(parents=True)
    tests.mkdir(parents=True)
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(gate, "INCLUDE_ROOT", include)
    monkeypatch.setattr(gate, "TESTS_ROOT", tests)
    monkeypatch.setattr(
        gate,
        "EXEMPTIONS_PATH",
        tmp_path / "docs" / "system" / "INTERFACE_TEST_EXEMPTIONS.yaml",
    )
    return include, tests


def _write_contract(tests: Path, registered: str) -> None:
    (tests / "test_demo.cpp").write_text(
        "using DemoImpls = ::testing::Types<" + registered + ">;\n",
        encoding="utf-8",
    )


def test_finds_only_classes_derived_from_requested_base(
    monkeypatch,
    tmp_path: Path,
) -> None:
    include, _ = _sandbox(monkeypatch, tmp_path)
    (include / "demo.hpp").write_text(
        "class Good : public DemoBase {};\n"
        "class Other : public OtherBase {};\n",
        encoding="utf-8",
    )
    assert [name for name, _ in gate.find_derived_classes("DemoBase")] == ["Good"]


def test_parses_multiline_typed_test_registration(tmp_path: Path) -> None:
    path = tmp_path / "contract.cpp"
    path.write_text(
        "using DemoImpls = ::testing::Types<\n"
        "    First,\n"
        "    Second\n"
        ">;\n",
        encoding="utf-8",
    )
    assert gate.find_registered_types(path, "DemoImpls") == {"First", "Second"}


def test_registered_implementation_passes(monkeypatch, tmp_path: Path) -> None:
    include, tests = _sandbox(monkeypatch, tmp_path)
    (include / "demo.hpp").write_text(
        "class Good : public DemoBase {};\n",
        encoding="utf-8",
    )
    _write_contract(tests, "Good")
    assert gate.check_contract(
        "DemoBase", "test_demo.cpp", "DemoImpls", {}, False
    ) == (0, 1)


def test_unregistered_implementation_is_a_violation(
    monkeypatch,
    tmp_path: Path,
) -> None:
    include, tests = _sandbox(monkeypatch, tmp_path)
    (include / "demo.hpp").write_text(
        "class Missing : public DemoBase {};\n",
        encoding="utf-8",
    )
    _write_contract(tests, "Known")
    assert gate.check_contract(
        "DemoBase", "test_demo.cpp", "DemoImpls", {}, False
    ) == (1, 1)


def test_declared_exemption_suppresses_violation(
    monkeypatch,
    tmp_path: Path,
) -> None:
    include, tests = _sandbox(monkeypatch, tmp_path)
    (include / "demo.hpp").write_text(
        "class Deferred : public DemoBase {};\n",
        encoding="utf-8",
    )
    _write_contract(tests, "Known")
    exemptions = {"Deferred": {"reason": "tracked", "remove_by_session": "J-X"}}
    assert gate.check_contract(
        "DemoBase", "test_demo.cpp", "DemoImpls", exemptions, False
    ) == (0, 1)


def test_live_repository_scan_completes_and_finds_interfaces() -> None:
    exemptions = gate.load_exemptions()
    violations = 0
    derived = 0
    for contract in gate.CONTRACTS:
        found, count = gate.check_contract(*contract, exemptions, False)
        violations += found
        derived += count
    assert derived > 0
    assert violations >= 0
