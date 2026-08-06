"""Tests for `tools/check_quantity_handoff.py` (Rule #41 / J-R7.RULE41.1).

Founded 2026-06-04 by J-STAGE3-CONSISTENCY.RULE41-EXT — the original gate
shipped without a dedicated test file (the live `QUANTITY_HANDOFF.yaml`
was the only fixture). The RULE41-EXT campaign needs explicit coverage of:

  * the new optional `kind:` field is accepted with all 3 enum values
    (`physical_quantity` | `ux_state_handoff` | `physical_architecture_coupling`),
  * a missing `kind:` is treated as `physical_quantity` (backward-compatible),
  * an unknown `kind:` is rejected with a clear message,
  * the pre-existing schema completeness + anti-drift + status policy still
    work (regression coverage).

Each test writes a synthetic `QUANTITY_HANDOFF.yaml` into a tmp tree and
runs the gate against that tree (no risk to the real registry). The pattern
mirrors `tools/tests/test_check_deprecation_lane.py`.

@req SR-RULE41-GATE-001 SR-RULE41-EXT-001 Rule #24 Rule #41
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict, List

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))

# The gate lives at tools/check_quantity_handoff.py (importable as a module
# once tools/ is on sys.path — same convention as other tools/tests/).
import check_quantity_handoff as gate  # noqa: E402  (sys.path insertion above)


# ---------------------------------------------------------------------------
# Fixture builders — minimal entries that satisfy the schema + anti-drift.
# ---------------------------------------------------------------------------


def _make_real_anchor(tmp_path: Path) -> tuple[Path, Path]:
    """Create two empty files inside `tmp_path` so the anti-drift grep can
    locate `file::symbol` anchors. The first is the establisher, the second
    is the commander. Both files contain a dummy symbol the gate can find.
    """
    est = tmp_path / "establisher.py"
    est.write_text("def establisher_symbol():\n    pass\n", encoding="utf-8")
    cmd = tmp_path / "commander.py"
    cmd.write_text("def commander_symbol():\n    pass\n", encoding="utf-8")
    return est, cmd


def _base_entry(
    eid: str,
    status: str,
    *,
    establisher_path: Path,
    commander_path: Path,
) -> Dict[str, Any]:
    """Return a minimal valid handoff entry whose anchors resolve in tmp_path.

    Used as the seed for the kind-validation tests: each test mutates the
    `kind` field (or omits it) and re-runs the gate.
    """
    est_rel = str(establisher_path.relative_to(establisher_path.parents[0]))
    cmd_rel = str(commander_path.relative_to(commander_path.parents[0]))
    return {
        "id": eid,
        "quantity": "synthetic quantity for the test",
        "establisher": {
            "stage": "Stage X.Y (synthetic establisher)",
            "ui": est_rel,  # the .py file doubles as the "ui" anchor
            "wire_field": "synthetic_field",
            "consumer": f"{est_rel}::establisher_symbol",
        },
        "commander": {
            "stage": "Stage A.B (synthetic commander)",
            "ui": cmd_rel,
            "backend": f"{cmd_rel}::commander_symbol",
            "commanded": "synthetic_commanded",
        },
        "status": status,
        "handoff_evidence": (
            "synthetic continuous-path evidence" if status == "continuous" else None
        ),
        "tracker": "tmp-test-tracker" if status == "discontinuous" else None,
        "remove_by_session": (
            "J-TMP-TEST-CLOSURE" if status == "discontinuous" else None
        ),
    }


def _write_registry(tmp_path: Path, entries: List[dict]) -> Path:
    """Write the synthetic registry into the tmp_path repo root layout."""
    docs_system = tmp_path / "docs" / "system"
    docs_system.mkdir(parents=True, exist_ok=True)
    target = docs_system / "QUANTITY_HANDOFF.yaml"
    import yaml as _yaml  # type: ignore

    target.write_text(
        _yaml.safe_dump({"handoffs": entries}, sort_keys=False),
        encoding="utf-8",
    )
    return target


# ---------------------------------------------------------------------------
# `kind:` field — the J-STAGE3-CONSISTENCY.RULE41-EXT addition.
# ---------------------------------------------------------------------------


class TestKindFieldAccepted:
    """The 3 enum values must all be accepted; missing ⇒ default
    `physical_quantity` (backward compat); unknown ⇒ rejected."""

    @pytest.mark.parametrize(
        "kind_value",
        [
            "physical_quantity",
            "ux_state_handoff",
            "physical_architecture_coupling",
        ],
    )
    def test_each_enum_kind_accepted(
        self, tmp_path: Path, kind_value: str
    ) -> None:
        est, cmd = _make_real_anchor(tmp_path)
        entry = _base_entry(
            "test-kind-accepted", "continuous",
            establisher_path=est, commander_path=cmd,
        )
        entry["kind"] = kind_value
        _write_registry(tmp_path, [entry])

        errs, count = gate.scan(tmp_path)
        assert count == 1
        assert errs == [], f"unexpected errs for kind={kind_value!r}: {errs}"

    def test_missing_kind_is_accepted_backward_compat(
        self, tmp_path: Path
    ) -> None:
        """Pre-RULE41-EXT entries (no `kind:` key) must still validate."""
        est, cmd = _make_real_anchor(tmp_path)
        entry = _base_entry(
            "test-kind-omitted", "continuous",
            establisher_path=est, commander_path=cmd,
        )
        # explicitly NO kind field — every founding entry (launch-attitude…,
        # mass-override…, mach-altitude…, vehicle-family…) shipped this way.
        assert "kind" not in entry
        _write_registry(tmp_path, [entry])

        errs, count = gate.scan(tmp_path)
        assert count == 1
        assert errs == [], f"missing-kind entry should validate: {errs}"

    def test_null_kind_is_accepted_backward_compat(
        self, tmp_path: Path
    ) -> None:
        """`kind: null` is also treated as the default (mirrors how the
        existing gate handles missing `tracker:` / `remove_by_session:`)."""
        est, cmd = _make_real_anchor(tmp_path)
        entry = _base_entry(
            "test-kind-null", "continuous",
            establisher_path=est, commander_path=cmd,
        )
        entry["kind"] = None
        _write_registry(tmp_path, [entry])

        errs, count = gate.scan(tmp_path)
        assert count == 1
        assert errs == [], f"null-kind entry should validate: {errs}"

    def test_unknown_kind_is_rejected(self, tmp_path: Path) -> None:
        """An unknown kind value must trigger a clear error message naming
        the entry id + the offending value + the allowed set."""
        est, cmd = _make_real_anchor(tmp_path)
        entry = _base_entry(
            "test-unknown-kind", "continuous",
            establisher_path=est, commander_path=cmd,
        )
        entry["kind"] = "bogus_unsupported_kind"
        _write_registry(tmp_path, [entry])

        errs, count = gate.scan(tmp_path)
        assert count == 1
        assert len(errs) == 1, f"expected 1 error, got {errs}"
        err = errs[0]
        assert "test-unknown-kind" in err
        assert "bogus_unsupported_kind" in err
        assert "physical_quantity" in err  # the enum is listed in the message
        assert "ux_state_handoff" in err
        assert "physical_architecture_coupling" in err


# ---------------------------------------------------------------------------
# Regression coverage — pre-existing rules still hold after the extension.
# ---------------------------------------------------------------------------


class TestPreExistingRules:
    """The kind-enum addition must NOT regress the rest of the gate."""

    def test_continuous_requires_handoff_evidence(self, tmp_path: Path) -> None:
        est, cmd = _make_real_anchor(tmp_path)
        entry = _base_entry(
            "test-continuous-missing-evidence", "continuous",
            establisher_path=est, commander_path=cmd,
        )
        entry["handoff_evidence"] = None  # drop the required field
        _write_registry(tmp_path, [entry])

        errs, _ = gate.scan(tmp_path)
        assert any("handoff_evidence" in e for e in errs), errs

    def test_discontinuous_requires_tracker_and_session(
        self, tmp_path: Path
    ) -> None:
        est, cmd = _make_real_anchor(tmp_path)
        entry = _base_entry(
            "test-discontinuous-missing", "discontinuous",
            establisher_path=est, commander_path=cmd,
        )
        entry["tracker"] = None
        entry["remove_by_session"] = None
        _write_registry(tmp_path, [entry])

        errs, _ = gate.scan(tmp_path)
        assert any("tracker" in e for e in errs), errs
        assert any("remove_by_session" in e for e in errs), errs

    def test_invalid_status_is_rejected(self, tmp_path: Path) -> None:
        est, cmd = _make_real_anchor(tmp_path)
        entry = _base_entry(
            "test-bad-status", "continuous",
            establisher_path=est, commander_path=cmd,
        )
        entry["status"] = "bogus"
        _write_registry(tmp_path, [entry])

        errs, _ = gate.scan(tmp_path)
        assert any("status must be one of" in e for e in errs), errs

    def test_duplicate_ids_are_rejected(self, tmp_path: Path) -> None:
        est, cmd = _make_real_anchor(tmp_path)
        e1 = _base_entry(
            "dup-id", "continuous",
            establisher_path=est, commander_path=cmd,
        )
        e2 = _base_entry(
            "dup-id", "continuous",
            establisher_path=est, commander_path=cmd,
        )
        _write_registry(tmp_path, [e1, e2])

        errs, count = gate.scan(tmp_path)
        assert count == 2
        assert any("duplicate id" in e for e in errs), errs

    def test_missing_consumer_symbol_trips_anti_drift(
        self, tmp_path: Path
    ) -> None:
        est, cmd = _make_real_anchor(tmp_path)
        entry = _base_entry(
            "test-missing-symbol", "continuous",
            establisher_path=est, commander_path=cmd,
        )
        # point the consumer at a symbol that does NOT exist in establisher.py.
        entry["establisher"]["consumer"] = (
            f"{Path(entry['establisher']['ui']).name}::not_a_real_symbol"
        )
        _write_registry(tmp_path, [entry])

        errs, _ = gate.scan(tmp_path)
        assert any("not_a_real_symbol" in e for e in errs), errs


# ---------------------------------------------------------------------------
# Live registry smoke — the real `docs/system/QUANTITY_HANDOFF.yaml` must
# validate cleanly under the extended gate (ensures the kind-enum widening
# did not break the founding entries that omit `kind:`).
# ---------------------------------------------------------------------------


def test_live_registry_is_clean() -> None:
    errs, count = gate.scan(REPO)
    assert count >= 5, (
        f"expected ≥ 5 founding handoffs in the live registry, got {count}"
    )
    assert errs == [], f"live registry has violations: {errs}"
