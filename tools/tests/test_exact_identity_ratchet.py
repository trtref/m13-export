"""Contract tests for the shared exact-identity ratchet."""

from __future__ import annotations

import copy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import exact_identity_ratchet as ratchet  # noqa: E402

RATCHET_ID = "test"
SOURCE = "test/source"


def _document(ids: list[str]) -> dict:
    return ratchet.build_v2_document(
        previous_v1={"schema_version": 1, "ceiling": len(ids)},
        previous_ceiling=len(ids),
        ratchet_id=RATCHET_ID,
        source=SOURCE,
        identities=ids,
        recorded_at="2026-07-31",
        recorded_in_session="J-TEST-EXACT-RATCHET",
        rationale="Reviewed synthetic exact baseline for shared contract testing.",
    )


def _tighten(previous: dict, ids: list[str]) -> dict:
    current = copy.deepcopy(previous)
    count, digest, normalized = ratchet.identity_signature(ids)
    current["baseline"] = {
        "count": count,
        "sha256": digest,
        "identities": normalized,
    }
    current["history"].append(
        {
            "recorded_at": "2026-08-01",
            "recorded_in_session": "J-TEST-TIGHTEN",
            "count": count,
            "sha256": digest,
            "rationale": "Reviewed removal of one resolved identity from baseline.",
        }
    )
    return current


def test_exact_set_passes() -> None:
    verdict = ratchet.classify(
        ["beta", "alpha"],
        _document(["alpha", "beta"]),
        ratchet_id=RATCHET_ID,
        source=SOURCE,
    )
    assert verdict.ok


def test_new_identity_is_regression() -> None:
    verdict = ratchet.classify(
        ["alpha", "beta"],
        _document(["alpha"]),
        ratchet_id=RATCHET_ID,
        source=SOURCE,
    )
    assert verdict.state == "regression"
    assert verdict.added == ("beta",)


def test_same_count_substitution_cannot_hide() -> None:
    verdict = ratchet.classify(
        ["alpha", "replacement"],
        _document(["alpha", "legacy"]),
        ratchet_id=RATCHET_ID,
        source=SOURCE,
    )
    assert verdict.state == "regression"
    assert verdict.added == ("replacement",)
    assert verdict.removed == ("legacy",)


def test_resolved_identity_requires_tightening() -> None:
    verdict = ratchet.classify(
        ["alpha"],
        _document(["alpha", "beta"]),
        ratchet_id=RATCHET_ID,
        source=SOURCE,
    )
    assert verdict.state == "tightening_required"


def test_valid_strict_tightening_passes_history_comparison() -> None:
    previous = _document(["alpha", "beta"])
    current = _tighten(previous, ["alpha"])
    assert ratchet.compare_history(
        previous,
        current,
        ratchet_id=RATCHET_ID,
        source=SOURCE,
    ) == []


def test_baseline_addition_is_rejected_even_with_history_event() -> None:
    previous = _document(["alpha"])
    current = copy.deepcopy(previous)
    count, digest, identities = ratchet.identity_signature(["alpha", "beta"])
    current["baseline"] = {
        "count": count,
        "sha256": digest,
        "identities": identities,
    }
    current["history"].append(
        {
            "recorded_at": "2026-08-01",
            "recorded_in_session": "J-ATTEMPT-BUMP",
            "count": count,
            "sha256": digest,
            "rationale": "Attempted baseline increase must never pass the ratchet.",
        }
    )
    issues = ratchet.compare_history(
        previous,
        current,
        ratchet_id=RATCHET_ID,
        source=SOURCE,
    )
    assert any("may not increase" in issue for issue in issues)
    assert any("strictly decrease" in issue for issue in issues)


def test_history_rewrite_is_rejected() -> None:
    previous = _document(["alpha"])
    current = copy.deepcopy(previous)
    current["history"][0]["recorded_in_session"] = "J-REWRITTEN"
    issues = ratchet.compare_history(
        previous,
        current,
        ratchet_id=RATCHET_ID,
        source=SOURCE,
    )
    assert any("not append-only" in issue for issue in issues)


def test_v1_migration_cannot_absorb_new_live_identity() -> None:
    previous = {"schema_version": 1, "ceiling": 2}
    current = ratchet.build_v2_document(
        previous_v1=previous,
        previous_ceiling=2,
        ratchet_id=RATCHET_ID,
        source=SOURCE,
        identities=["legacy", "new"],
        recorded_at="2026-07-31",
        recorded_in_session="J-TEST-MIGRATION",
        rationale="Reviewed migration fixture containing a forbidden new identity.",
    )
    issues = ratchet.validate_v1_migration(
        previous,
        current,
        ["legacy"],
        previous_ceiling_key="ceiling",
        ratchet_id=RATCHET_ID,
        source=SOURCE,
    )
    assert any("may not absorb new" in issue for issue in issues)
