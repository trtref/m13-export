from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "tools" / "run_frg_portable_diagnostic.py"

spec = importlib.util.spec_from_file_location("run_frg_portable_diagnostic", MODULE_PATH)
assert spec is not None and spec.loader is not None
diagnostic = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = diagnostic
spec.loader.exec_module(diagnostic)
runtime_io = sys.modules["frg_runtime_io_closure"]


def test_live_preflight_is_diagnostic_only_and_blocked_on_exact_missing_inputs() -> None:
    report = diagnostic.execute(ROOT, "preflight", 5, 1)
    assert report["status"] == "run_blocked"
    assert report["claim_class"] == "diagnostic_only"
    assert report["g0_status"] == "BLOCKED_INDEFINITE"
    assert report["oracle_eligible"] is False
    assert report["parity_eligible"] is False
    assert report["milestone_a_eligible"] is False
    assert report["preflight"]["missing_runtime_inputs"] == ["target3.dat", "launchp.dat"]
    assert report["run"]["attempted"] is False
    assert report["source_closure"]["captured"] is False
    assert report["runtime_io_closure"]["captured"] is False
    assert report["dynamic_io_provenance"]["classified_callsite_count"] == 25
    assert report["dynamic_io_provenance"]["execution_safe"] is False


def test_build_probe_compiles_but_refuses_unsafe_run() -> None:
    report = diagnostic.execute(ROOT, "build-probe", 5, 1)
    repeated = diagnostic.execute(ROOT, "build-probe", 5, 1)
    assert report["build"]["attempted"] is True
    assert report["build"]["returncode"] == 0
    assert report["build"]["binary_sha256"]
    assert report["status"] == "run_blocked"
    assert report["blockers"] == [
        "historical_runtime_inputs_missing",
        "runtime_io_static_input_missing",
        "runtime_io_dynamic_path_unresolved",
    ]
    assert report["run"]["attempted"] is False
    assert report["source_closure"]["captured"] is True
    assert report["source_closure"]["file_count"] >= 50
    assert report["source_closure"]["alias_count"] == len(diagnostic.CASE_ALIASES)
    assert report["source_closure"]["aggregate_sha256"]
    assert report["runtime_io_closure"]["callsite_count"] == 66
    assert report["runtime_io_closure"]["dynamic_path_count"] == 25
    assert report["runtime_io_closure"]["missing_literal_inputs"] == [
        "launchp.dat",
        "target3.dat",
        "tr1300.dat",
        "tr1300w.dat",
    ]
    assert report["runtime_io_closure"]["execution_safe"] is False
    assert report["dynamic_io_provenance"]["provenance_status_counts"] == {
        "resolved": 11,
        "partial": 6,
        "unreachable": 8,
    }
    assert report["dynamic_io_provenance"]["reachability_counts"] == {
        "current_portable_path": 8,
        "branch_gated": 9,
        "no_portable_caller": 8,
    }
    assert report == repeated


def test_cli_returns_blocked_exit_and_machine_readable_report() -> None:
    result = subprocess.run(
        [sys.executable, str(MODULE_PATH), "--mode", "preflight"],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 2
    report = json.loads(result.stdout)
    assert report["status"] == "run_blocked"
    assert report["oracle_eligible"] is False


def test_cli_rejects_negative_indices() -> None:
    result = subprocess.run(
        [sys.executable, str(MODULE_PATH), "--launch", "-1"],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 2
    assert "must be non-negative" in result.stderr


def test_cli_can_emit_source_closure_despite_expected_run_block() -> None:
    result = subprocess.run(
        [
            sys.executable,
            str(MODULE_PATH),
            "--mode",
            "build-probe",
            "--output",
            "source-closure",
        ],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    closure = json.loads(result.stdout)
    assert closure["captured"] is True
    assert closure["aggregate_sha256"]


def test_runtime_io_scanner_excludes_commented_calls_and_classifies_active_calls() -> None:
    source = '''
// fopen("ignored.dat", "r");
/* fopen("also_ignored.dat", "w"); */
FILE* first = fopen("input.dat", "rb");
FILE* second = fopen(resolve_path("out.dat", root), "w+");
'''
    calls = runtime_io.scan_fopen_calls(source, "legacy:test.cpp")
    assert calls == [
        {
            "source": "legacy:test.cpp",
            "line": 4,
            "path_expression": '"input.dat"',
            "mode_expression": '"rb"',
            "path_kind": "literal",
            "literal_path": "input.dat",
            "access": "read",
        },
        {
            "source": "legacy:test.cpp",
            "line": 5,
            "path_expression": 'resolve_path("out.dat", root)',
            "mode_expression": '"w+"',
            "path_kind": "dynamic",
            "literal_path": None,
            "access": "read_write",
        },
    ]


def test_runtime_io_scanner_fails_on_unterminated_call() -> None:
    with pytest.raises(runtime_io.RuntimeIoClosureError, match="unterminated fopen"):
        runtime_io.scan_fopen_calls('fopen("input.dat", "r"', "legacy:bad.cpp")


def test_runtime_io_closure_rejects_literal_path_escape(tmp_path: Path) -> None:
    legacy = tmp_path / "legacy_simulator_rajeh_v4"
    legacy.mkdir()
    source = legacy / "escape.cpp"
    source.write_text('FILE* stream = fopen("../escape.dat", "w");\n', encoding="utf-8")
    closure = runtime_io.capture_runtime_io_closure(
        tmp_path,
        legacy,
        {"files": [{"location": "legacy:escape.cpp", "roles": ["compile_dependency"]}]},
        {},
    )
    assert closure["escaping_literal_paths"] == ["../escape.dat"]
    assert closure["execution_safe"] is False


def test_cli_can_emit_runtime_io_closure_without_executing_main1() -> None:
    result = subprocess.run(
        [
            sys.executable,
            str(MODULE_PATH),
            "--mode",
            "build-probe",
            "--output",
            "runtime-io-closure",
        ],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    closure = json.loads(result.stdout)
    assert closure["captured"] is True
    assert closure["execution_safe"] is False
    assert closure["dynamic_path_count"] == 25
