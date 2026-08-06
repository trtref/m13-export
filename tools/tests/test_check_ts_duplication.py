"""Rule #59 contract tests for the Rule #23 TS/Vue scanner."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from _duplication_gate import DOMAIN_CONFIGS  # noqa: E402
from tests._duplication_gate_test_support import (  # noqa: E402
    assert_empty_scope_is_safe,
    assert_generated_files_are_excluded,
    assert_live_repository_scan_completes,
    assert_three_file_duplicate_detected,
    assert_two_file_copy_is_below_threshold,
)

CONFIG = DOMAIN_CONFIGS["ts_vue"]


def test_ts_negative_three_file_duplicate(tmp_path: Path) -> None:
    assert_three_file_duplicate_detected(CONFIG, tmp_path)


def test_ts_positive_two_file_copy(tmp_path: Path) -> None:
    assert_two_file_copy_is_below_threshold(CONFIG, tmp_path)


def test_ts_generated_exemption(tmp_path: Path) -> None:
    assert_generated_files_are_excluded(CONFIG, tmp_path)


def test_ts_empty_scope_edge(tmp_path: Path) -> None:
    assert_empty_scope_is_safe(CONFIG, tmp_path)


def test_ts_live_repository_smoke() -> None:
    assert_live_repository_scan_completes(CONFIG)
