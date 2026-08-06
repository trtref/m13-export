"""Tests for tools/ci_summary.py — CI all-green gate + summary reporter.

Covers:
  1. --report mode prints markdown containing "VERDICT"
  2. --json mode returns valid JSON with a "verdict" key
  3. --check returns exit 0 when all probes pass (mocked)
  4. --check returns exit 1 when any probe fails (mocked)
  5. SRS probe parses live SRS.yaml and returns count > 700
  6. C++ probe handles missing build/ gracefully (returns SKIP)
  7. format_report includes correct icons for each status
  8. probe_playwright always returns SKIP

@req SR-CI-GATE-001
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from unittest.mock import patch

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
TOOL_PATH = REPO_ROOT / "tools" / "ci_summary.py"

_spec = importlib.util.spec_from_file_location("ci_summary", TOOL_PATH)
_mod = importlib.util.module_from_spec(_spec)
import sys as _sys
_sys.modules["ci_summary"] = _mod
_spec.loader.exec_module(_mod)

ProbeResult = _mod.ProbeResult
format_report = _mod.format_report
format_json = _mod.format_json
verdict = _mod.verdict
run_all_probes = _mod.run_all_probes
main = _mod.main
probe_srs = _mod.probe_srs
probe_cxx = _mod.probe_cxx
probe_playwright = _mod.probe_playwright


# ------------------------------------------------------------------
# Test 1: --report mode prints markdown output containing "VERDICT"
# ------------------------------------------------------------------
class TestReportMode:
    def test_report_contains_verdict(self):
        results = [ProbeResult("demo", "pass", 42, "42 items")]
        report = format_report(results)
        assert "VERDICT" in report

    def test_report_all_green_verdict(self):
        results = [ProbeResult("a", "pass", 10), ProbeResult("b", "skip")]
        report = format_report(results)
        assert "ALL GREEN" in report
        assert "✅" in report

    def test_report_failed_verdict(self):
        results = [ProbeResult("a", "pass", 10), ProbeResult("b", "fail", 0, "boom")]
        report = format_report(results)
        assert "FAILED" in report
        assert "❌" in report


# ------------------------------------------------------------------
# Test 2: --json mode returns valid JSON with a "verdict" key
# ------------------------------------------------------------------
class TestJsonMode:
    def test_json_valid_with_verdict_key(self):
        results = [ProbeResult("x", "pass", 5)]
        raw = format_json(results)
        data = json.loads(raw)
        assert "verdict" in data
        assert data["verdict"] == "ALL GREEN"

    def test_json_probes_array(self):
        results = [ProbeResult("a", "pass", 1), ProbeResult("b", "fail", 0)]
        data = json.loads(format_json(results))
        assert len(data["probes"]) == 2
        assert data["probes"][0]["name"] == "a"
        assert data["verdict"] == "FAILED"


# ------------------------------------------------------------------
# Test 3: --check returns exit 0 when no probe fails
# ------------------------------------------------------------------
class TestCheckPass:
    def test_check_exit_0_all_pass(self):
        passing = [
            ProbeResult("a", "pass", 10),
            ProbeResult("b", "pass", 20),
            ProbeResult("c", "skip", detail="not available"),
        ]
        with patch.object(_mod, "run_all_probes", return_value=passing):
            rc = main(["--check"])
        assert rc == 0


# ------------------------------------------------------------------
# Test 4: --check returns exit 1 when any probe fails
# ------------------------------------------------------------------
class TestCheckFail:
    def test_check_exit_1_on_failure(self):
        mixed = [
            ProbeResult("good", "pass", 10),
            ProbeResult("bad", "fail", 0, "something broke"),
        ]
        with patch.object(_mod, "run_all_probes", return_value=mixed):
            rc = main(["--check"])
        assert rc == 1


# ------------------------------------------------------------------
# Test 5: SRS probe parses the YAML correctly and returns count > 700
# ------------------------------------------------------------------
class TestSrsProbe:
    def test_srs_parses_and_count_gt_700(self):
        result = probe_srs()
        assert result.status == "pass", f"SRS probe failed: {result.detail}"
        assert result.count is not None
        assert result.count > 700, f"Expected > 700 SRS entries, got {result.count}"


# ------------------------------------------------------------------
# Test 6: Tool handles missing build/ directory gracefully
# ------------------------------------------------------------------
class TestCxxProbeMissingBuild:
    def test_missing_build_returns_skip(self):
        fake_root = Path("/nonexistent/repo/root")
        with patch.object(_mod, "REPO_ROOT", fake_root):
            result = probe_cxx()
        assert result.status == "skip"
        assert "not found" in result.detail


# ------------------------------------------------------------------
# Test 7: format_report includes correct icons for each status
# ------------------------------------------------------------------
class TestReportIcons:
    def test_icons_present(self):
        results = [
            ProbeResult("alpha", "pass", 1, "ok"),
            ProbeResult("beta", "fail", 0, "bad"),
            ProbeResult("gamma", "skip", detail="n/a"),
        ]
        report = format_report(results)
        assert "✅" in report
        assert "❌" in report
        assert "⏸" in report


# ------------------------------------------------------------------
# Test 8: probe_playwright always returns SKIP
# ------------------------------------------------------------------
class TestPlaywrightProbe:
    def test_playwright_always_skip(self):
        result = probe_playwright()
        assert result.status == "skip"
        assert "SKIP" in result.detail
