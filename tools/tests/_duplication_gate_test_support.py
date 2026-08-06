"""Shared Rule #23 language-gate contract assertions."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from _duplication_gate import DomainConfig, PROJECT_ROOT, scan_domain

_PYTHON_BLOCK = """\
def reusable_transform(value: float) -> tuple[float, dict[str, float]]:
    adjusted_value = value + 1.0
    scaled_value = adjusted_value * 2.0
    bounded_value = max(scaled_value, 0.0)
    result_payload = {"adjusted_value": adjusted_value, "scaled_value": scaled_value}
    audit_payload = {"input_value": value, "bounded_value": bounded_value}
    return bounded_value, {**result_payload, **audit_payload}
"""

_C_LIKE_BLOCK = """\
double reusable_transform(double input_value) {
    const double adjusted_value = input_value + 1.0;
    const double scaled_value = adjusted_value * 2.0;
    const double bounded_value = scaled_value > 0.0 ? scaled_value : 0.0;
    const double audit_value = adjusted_value + bounded_value;
    const double result_value = audit_value + scaled_value;
    return result_value;
}
"""


def _fixture_config(config: DomainConfig) -> DomainConfig:
    return replace(config, roots=("src",))


def _suffix_for(config: DomainConfig) -> str:
    return {
        "ts_vue": ".ts",
        "python": ".py",
        "cpp": ".cpp",
    }[config.key]


def _block_for(config: DomainConfig) -> str:
    return _PYTHON_BLOCK if config.key == "python" else _C_LIKE_BLOCK


def _write_copies(
    root: Path,
    config: DomainConfig,
    count: int,
    *,
    generated: bool = False,
) -> None:
    source_root = root / "src"
    source_root.mkdir(parents=True, exist_ok=True)
    marker = "_generated" if generated else ""
    for index in range(count):
        (source_root / f"copy_{index}{marker}{_suffix_for(config)}").write_text(
            _block_for(config),
            encoding="utf-8",
        )


def assert_three_file_duplicate_detected(
    config: DomainConfig,
    tmp_path: Path,
) -> None:
    _write_copies(tmp_path, config, 3)
    summary = scan_domain(_fixture_config(config), project_root=tmp_path)
    assert not summary.errors
    assert summary.findings
    assert all(len(finding.paths) == 3 for finding in summary.findings)


def assert_two_file_copy_is_below_threshold(
    config: DomainConfig,
    tmp_path: Path,
) -> None:
    _write_copies(tmp_path, config, 2)
    summary = scan_domain(_fixture_config(config), project_root=tmp_path)
    assert not summary.errors
    assert summary.findings == ()


def assert_generated_files_are_excluded(
    config: DomainConfig,
    tmp_path: Path,
) -> None:
    _write_copies(tmp_path, config, 3, generated=True)
    summary = scan_domain(_fixture_config(config), project_root=tmp_path)
    assert summary.scanned_file_count == 0
    assert summary.findings == ()


def assert_empty_scope_is_safe(
    config: DomainConfig,
    tmp_path: Path,
) -> None:
    (tmp_path / "src").mkdir()
    summary = scan_domain(_fixture_config(config), project_root=tmp_path)
    assert summary.scanned_file_count == 0
    assert summary.findings == ()
    assert not summary.errors


def assert_live_repository_scan_completes(config: DomainConfig) -> None:
    summary = scan_domain(config, project_root=PROJECT_ROOT)
    assert summary.scanned_file_count > 0
    assert not summary.errors
    assert len(summary.fingerprint_root_sha256) == 64
