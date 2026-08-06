"""Rule #59 tests for the blocking Rule #23 baseline ratchet."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import check_shared_helper_reuse as gate  # noqa: E402
from _duplication_gate import DOMAIN_CONFIGS, Finding, ScanSummary  # noqa: E402


def _root(fingerprints: list[str]) -> str:
    return hashlib.sha256(
        "\n".join(sorted(fingerprints)).encode("ascii")
    ).hexdigest()


def _summary(domain: str, labels: list[str]) -> ScanSummary:
    findings = []
    for label in labels:
        fingerprint = hashlib.sha256(label.encode("utf-8")).hexdigest()
        findings.append(
            Finding(
                domain=domain,
                block_sha256=hashlib.sha256(
                    f"block:{label}".encode("utf-8")
                ).hexdigest(),
                fingerprint=fingerprint,
                token_count=30,
                paths=(f"{domain}/a", f"{domain}/b", f"{domain}/c"),
                lines=(1, 1, 1),
                preview=("alpha beta gamma",),
            )
        )
    findings.sort(key=lambda finding: finding.fingerprint)
    fingerprints = [finding.fingerprint for finding in findings]
    return ScanSummary(
        domain=domain,
        scanned_file_count=3,
        findings=tuple(findings),
        fingerprint_root_sha256=_root(fingerprints),
        errors=(),
    )


def _summaries(extra_python: bool = False) -> dict[str, ScanSummary]:
    return {
        key: _summary(
            key,
            [f"{key}:legacy", f"{key}:new"]
            if key == "python" and extra_python
            else [f"{key}:legacy"],
        )
        for key in DOMAIN_CONFIGS
    }


def _baseline(
    summaries: dict[str, ScanSummary] | None = None,
) -> dict[str, object]:
    return gate.build_baseline_payload(
        summaries or _summaries(),
        tracking_session="J-TEST-RULE23",
        baseline_date="2026-07-26",
    )


def _debt_registry(
    baseline: dict[str, object] | None = None,
) -> dict[str, object]:
    baseline = baseline or _baseline()
    domains = baseline["domains"]
    assert isinstance(domains, dict)
    entries = []
    for domain, debt_id in gate.DEBT_IDS.items():
        domain_baseline = domains[domain]
        assert isinstance(domain_baseline, dict)
        entries.append(
            {
                "id": debt_id,
                "kind": "reusability_debt",
                "status": "open",
                "pattern": gate.ALGORITHM_ID,
                "finding_count": domain_baseline["finding_count"],
                "fingerprint_root_sha256": domain_baseline[
                    "fingerprint_root_sha256"
                ],
                "remove_by_session": f"J-TEST-{domain.upper()}",
            }
        )
    return {"schema_version": 1, "entries": entries}


def test_matching_baseline_passes() -> None:
    summaries = _summaries()
    issues, additions = gate.compare_with_baseline(
        gate.validate_baseline(_baseline(summaries)),
        summaries,
    )
    assert issues == []
    assert all(not values for values in additions.values())


def test_new_duplicate_fingerprint_is_blocking() -> None:
    baseline = gate.validate_baseline(_baseline())
    current = _summaries(extra_python=True)
    issues, additions = gate.compare_with_baseline(baseline, current)
    assert any("new/expanded" in issue for issue in issues)
    assert len(additions["python"]) == 1


def test_removed_duplicate_requires_reviewed_baseline_update() -> None:
    current = _summaries()
    baseline = gate.validate_baseline(
        _baseline(_summaries(extra_python=True))
    )
    issues, _ = gate.compare_with_baseline(baseline, current)
    assert any("resolved/moved" in issue for issue in issues)


def test_malformed_baseline_is_rejected() -> None:
    malformed = _baseline()
    malformed["algorithm"] = "unknown"
    with pytest.raises(ValueError, match="algorithm"):
        gate.validate_baseline(malformed)


def test_unsorted_or_duplicate_fingerprint_list_is_rejected() -> None:
    malformed = _baseline()
    domains = malformed["domains"]
    assert isinstance(domains, dict)
    python_domain = domains["python"]
    assert isinstance(python_domain, dict)
    fingerprints = python_domain["fingerprints"]
    assert isinstance(fingerprints, list)
    fingerprints.append(fingerprints[0])
    python_domain["finding_count"] = len(fingerprints)
    with pytest.raises(ValueError, match="sorted and unique"):
        gate.validate_baseline(malformed)


def test_fingerprint_root_must_cover_the_exact_list() -> None:
    malformed = _baseline()
    domains = malformed["domains"]
    assert isinstance(domains, dict)
    python_domain = domains["python"]
    assert isinstance(python_domain, dict)
    python_domain["fingerprint_root_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="does not match fingerprints"):
        gate.validate_baseline(malformed)


def test_missing_baseline_fails_loud(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="missing"):
        gate.load_baseline(tmp_path / "missing.json")


def test_baseline_round_trip(tmp_path: Path) -> None:
    payload = _baseline()
    path = tmp_path / "baseline.json"
    gate._write_baseline(path, payload)
    assert gate.load_baseline(path) == json.loads(
        path.read_text(encoding="utf-8")
    )


def test_mock_debt_binding_matches_baseline() -> None:
    baseline = gate.validate_baseline(_baseline())
    assert gate.compare_debt_bindings(
        baseline,
        _debt_registry(baseline),
    ) == []


def test_mock_debt_count_drift_is_blocking() -> None:
    baseline = gate.validate_baseline(_baseline())
    debt = _debt_registry(baseline)
    entries = debt["entries"]
    assert isinstance(entries, list)
    python_entry = next(
        entry
        for entry in entries
        if isinstance(entry, dict)
        and entry.get("id") == gate.DEBT_IDS["python"]
    )
    python_entry["finding_count"] = 999
    issues = gate.compare_debt_bindings(baseline, debt)
    assert any("finding_count" in issue for issue in issues)


def test_missing_mock_debt_binding_is_blocking() -> None:
    baseline = gate.validate_baseline(_baseline())
    debt = _debt_registry(baseline)
    entries = debt["entries"]
    assert isinstance(entries, list)
    debt["entries"] = [
        entry
        for entry in entries
        if not (
            isinstance(entry, dict)
            and entry.get("id") == gate.DEBT_IDS["cpp"]
        )
    ]
    issues = gate.compare_debt_bindings(baseline, debt)
    assert any("missing MOCK_DEBT" in issue for issue in issues)


def test_live_repository_matches_committed_baseline() -> None:
    baseline = gate.load_baseline()
    summaries = gate.scan_repository()
    issues, _ = gate.compare_with_baseline(baseline, summaries)
    assert issues == []
