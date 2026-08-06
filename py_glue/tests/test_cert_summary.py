"""Tests for tools/generate_cert_summary.py (SR-CERT-SUMMARY-001)."""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
TOOL = REPO_ROOT / "tools" / "generate_cert_summary.py"

sys.path.insert(0, str(TOOL.parent))
from generate_cert_summary import (
    build_summary,
    collect_algorithm_reach,
    collect_mock_debt,
    collect_source_classification,
    collect_sr_summary,
    collect_test_summary,
    collect_compliance,
    compute_readiness,
    format_report,
    main,
)


class TestSRParsing:
    def test_parses_real_srs(self):
        sr = collect_sr_summary(REPO_ROOT)
        assert sr["found"] is True
        assert sr["total"] > 100

    def test_counts_by_dal(self):
        sr = collect_sr_summary(REPO_ROOT)
        assert "A" in sr["by_dal"] or "B" in sr["by_dal"]
        assert sum(sr["by_dal"].values()) == sr["total"]

    def test_missing_srs_yaml(self, tmp_path):
        sr = collect_sr_summary(tmp_path)
        assert sr["found"] is False
        assert sr["total"] == 0

    def test_gaps_for_missing_verification(self, tmp_path):
        srs_dir = tmp_path / "docs" / "system"
        srs_dir.mkdir(parents=True)
        (srs_dir / "SRS.yaml").write_text(yaml.dump({
            "requirements": [
                {"id": "SR-TEST-001", "dal": "A"},
                {"id": "SR-TEST-002", "dal": "B", "verification": "test", "test_file": "foo.py"},
            ]
        }))
        sr = collect_sr_summary(tmp_path)
        assert sr["total"] == 2
        gap_ids = [g["id"] for g in sr["gaps"]]
        assert "SR-TEST-001" in gap_ids


class TestTestCounting:
    def test_counts_real_repo(self):
        ts = collect_test_summary(REPO_ROOT)
        assert ts["cpp_gtest"] > 0
        assert ts["python_pytest"] > 0
        assert ts["total_files"] > 50

    def test_empty_dir(self, tmp_path):
        ts = collect_test_summary(tmp_path)
        assert ts["total_files"] == 0


class TestSourceClassification:
    def test_scans_real_repo(self):
        src = collect_source_classification(REPO_ROOT)
        assert src["found"] is True
        assert src["total"] > 50

    def test_missing_dir(self, tmp_path):
        src = collect_source_classification(tmp_path)
        assert src["found"] is False


class TestReadiness:
    def test_green(self):
        sr = {"gaps": [], "by_dal": {"C": 5}}
        reach = {"orphan": 0}
        mock = {"without_remove_by_session": [], "dal_a_mocks": []}
        source = {"missing": 0}
        assert compute_readiness(sr, reach, mock, source) == "GREEN"

    def test_yellow_orphans(self):
        sr = {"gaps": [], "by_dal": {}}
        reach = {"orphan": 2}
        mock = {"without_remove_by_session": [], "dal_a_mocks": []}
        source = {"missing": 0}
        assert compute_readiness(sr, reach, mock, source) == "YELLOW"

    def test_yellow_missing_source(self):
        sr = {"gaps": [], "by_dal": {}}
        reach = {"orphan": 0}
        mock = {"without_remove_by_session": [], "dal_a_mocks": []}
        source = {"missing": 5}
        assert compute_readiness(sr, reach, mock, source) == "YELLOW"

    def test_red_dal_a_gap(self):
        sr = {"gaps": [{"id": "SR-X", "dal": "A", "reason": "missing test"}]}
        reach = {"orphan": 0}
        mock = {"without_remove_by_session": ["m1"], "dal_a_mocks": ["m1"]}
        source = {"missing": 0}
        assert compute_readiness(sr, reach, mock, source) == "RED"


class TestJsonOutput:
    def test_valid_json(self):
        result = subprocess.run(
            [sys.executable, str(TOOL), "--json"],
            capture_output=True, text=True, timeout=60,
        )
        assert result.returncode == 0
        data = json.loads(result.stdout)
        assert "readiness" in data
        assert "sr_summary" in data
        assert "test_summary" in data
        assert "generated_at" in data

    def test_json_no_source_gaps_list(self):
        result = subprocess.run(
            [sys.executable, str(TOOL), "--json"],
            capture_output=True, text=True, timeout=60,
        )
        data = json.loads(result.stdout)
        assert "gaps" not in data.get("source_summary", {})


class TestReportOutput:
    def test_report_has_sections(self):
        summary = build_summary(REPO_ROOT)
        report = format_report(summary)
        assert "# JIHAD Certification Evidence Summary" in report
        assert "## 1. System Requirements" in report
        assert "## 2. Test Coverage" in report
        assert "## 3. Source Classification" in report
        assert "## 4. Algorithm Reach" in report
        assert "## 5. Mock Debt" in report
        assert "## 7. Gaps & Actions Required" in report


class TestCheckMode:
    def test_check_returns_int(self):
        code = main(["--check"])
        assert code in (0, 1)


class TestAlgorithmReach:
    def test_real_repo(self):
        ar = collect_algorithm_reach(REPO_ROOT)
        if ar["found"]:
            assert ar["total"] > 0
            assert ar["wired"] > 0

    def test_missing_file(self, tmp_path):
        ar = collect_algorithm_reach(tmp_path)
        assert ar["found"] is False


class TestMockDebt:
    def test_real_repo(self):
        md = collect_mock_debt(REPO_ROOT)
        if md["found"]:
            assert md["total"] > 0

    def test_missing_file(self, tmp_path):
        md = collect_mock_debt(tmp_path)
        assert md["found"] is False


class TestCompliance:
    def test_real_repo(self):
        comp = collect_compliance(REPO_ROOT)
        assert comp["endpoint_exists"] is True
        assert len(comp["standards_covered"]) > 0
