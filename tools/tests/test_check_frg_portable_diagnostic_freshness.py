from __future__ import annotations

import copy
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "tools" / "check_frg_portable_diagnostic_freshness.py"
REPORT = ROOT / "docs" / "system" / "FRG_PORTABLE_DIAGNOSTIC_REPORT.json"

spec = importlib.util.spec_from_file_location("check_frg_portable_diagnostic_freshness", MODULE_PATH)
assert spec is not None and spec.loader is not None
gate = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = gate
spec.loader.exec_module(gate)


def load_live_report() -> dict:
    return json.loads(REPORT.read_text(encoding="utf-8"))


def test_environment_specific_compiler_and_binary_fields_are_explicitly_exempt() -> None:
    expected = load_live_report()
    observed = copy.deepcopy(expected)
    observed["compiler"]["path"] = "/different/g++"
    observed["compiler"]["version"] = "different compiler"
    observed["build"]["binary_sha256"] = "f" * 64
    observed["build"]["stdout_sha256"] = "e" * 64
    observed["build"]["stderr_sha256"] = "d" * 64
    assert gate.check_reports(expected, observed, observed) == []


def test_semantic_drift_is_rejected_with_exact_path() -> None:
    expected = load_live_report()
    observed = copy.deepcopy(expected)
    observed["claim_class"] = "historical_oracle"
    findings = gate.check_reports(expected, observed, observed)
    assert any("$.claim_class" in finding and "semantic freshness" in finding for finding in findings)


def test_same_environment_nondeterminism_is_rejected() -> None:
    expected = load_live_report()
    second = copy.deepcopy(expected)
    second["build"]["binary_sha256"] = "0" * 64
    findings = gate.check_reports(expected, expected, second)
    assert any("not byte-deterministic" in finding for finding in findings)
    assert any("$.build.binary_sha256" in finding for finding in findings)


def test_malformed_report_fails_closed(tmp_path: Path) -> None:
    malformed = tmp_path / "report.json"
    malformed.write_text("[]", encoding="utf-8")
    with pytest.raises(gate.FreshnessError, match="JSON object"):
        gate.load_report(malformed)


def test_missing_compiler_identity_fails_closed() -> None:
    report = load_live_report()
    report["compiler"].pop("version")
    findings = gate.check_reports(report, report, report)
    assert any("compiler version is missing" in finding for finding in findings)
    assert any("compiler.version" in finding for finding in findings)


def test_stale_durable_report_is_detected_by_live_probe(tmp_path: Path) -> None:
    stale = load_live_report()
    stale["case_aliases"].pop("atmo.bin")
    report = tmp_path / "stale.json"
    report.write_text(json.dumps(stale), encoding="utf-8")
    findings = gate.run_checks(ROOT, report)
    assert any("$.case_aliases.atmo.bin" in finding for finding in findings)


def test_live_repository_report_is_fresh_and_reproducible() -> None:
    assert gate.run_checks(ROOT) == []


def test_cli_live_repository_smoke() -> None:
    result = subprocess.run(
        [sys.executable, str(MODULE_PATH), "--check"],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "reproducibility_runs=2" in result.stdout
