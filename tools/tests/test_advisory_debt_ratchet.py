"""Contract tests for the shared Rule #60 exact-debt ratchet."""

from __future__ import annotations

import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import advisory_debt_ratchet as ratchet  # noqa: E402


def _block(ids: list[str]) -> dict:
    count, digest = ratchet.finding_signature(ids)
    return {
        "metric": ratchet.METRIC,
        "baseline_count": count,
        "baseline_sha256": digest,
        "history": [
            {
                "recorded_at": "2026-07-31",
                "recorded_in_session": "J-RULE60-TEMPORAL-INTEGRITY",
                "count": count,
                "sha256": digest,
                "rationale": "Initial exact legacy-debt pin after reviewed audit.",
            }
        ],
    }


def test_signature_is_order_independent_and_deduplicated():
    assert ratchet.finding_signature(["b", "a", "a"]) == ratchet.finding_signature(
        ["a", "b"]
    )


def test_exact_finding_set_passes():
    verdict = ratchet.classify("tools/check_x.py", ["a", "b"], _block(["a", "b"]))
    assert verdict.state == "ok"
    assert verdict.issue is None


def test_added_finding_is_blocking_regression():
    verdict = ratchet.classify(
        "tools/check_x.py",
        ["a", "b", "c"],
        _block(["a", "b"]),
    )
    assert verdict.state == "regression"
    assert verdict.issue is not None


def test_resolved_finding_requires_same_change_tightening():
    verdict = ratchet.classify("tools/check_x.py", ["a"], _block(["a", "b"]))
    assert verdict.state == "tightening_required"


def test_same_count_identity_churn_is_blocked():
    verdict = ratchet.classify("tools/check_x.py", ["a", "c"], _block(["a", "b"]))
    assert verdict.state == "identity_churn"


def test_missing_history_is_invalid_baseline():
    block = _block(["a"])
    block["history"] = []
    verdict = ratchet.classify("tools/check_x.py", ["a"], block)
    assert verdict.state == "invalid_baseline"


def test_history_count_must_strictly_decrease():
    block = _block(["a"])
    block["history"].append(dict(block["history"][0]))
    issues = ratchet.validate_ratchet_block(block)
    assert any("strictly decrease" in issue for issue in issues)


def test_enforce_fails_loud_when_registry_entry_is_missing(tmp_path, capsys):
    registry = tmp_path / "deadlines.yaml"
    registry.write_text(
        yaml.safe_dump({"schema_version": 3, "entries": []}),
        encoding="utf-8",
    )
    assert ratchet.enforce("tools/check_x.py", ["a"], registry) == 2
    assert "expected exactly one entry" in capsys.readouterr().out


def test_enforce_passes_with_live_exact_registry(tmp_path):
    block = _block(["a", "b"])
    registry = tmp_path / "deadlines.yaml"
    registry.write_text(
        yaml.safe_dump(
            {
                "schema_version": 3,
                "entries": [
                    {
                        "rule_number": 1,
                        "gate": "tools/check_x.py",
                        "status": "flipped",
                        "blocking_mode": "ratchet",
                        "ratchet": block,
                    }
                ],
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    assert ratchet.enforce("tools/check_x.py", ["b", "a"], registry) == 0
